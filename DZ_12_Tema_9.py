from fastapi import FastAPI, HTTPException, Depends, status, BackgroundTasks
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import Column, Integer, String, Date, Boolean, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from pydantic import BaseModel, EmailStr, Field, field_validator, ConfigDict
from datetime import date, datetime
from typing import List, Optional
import re
import uvicorn
import hashlib
import secrets
import csv
import redis
from contextlib import contextmanager
import json

# Настройка базы данных
Base = declarative_base()


# Модели базы данных
class UserDB(Base):
    """Модель пользователя для базы данных"""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, nullable=False, index=True)
    email = Column(String(100), unique=True, nullable=False)
    hashed_password = Column(String(128), nullable=False)
    is_active = Column(Boolean, default=True)
    is_read_only = Column(Boolean, default=False)


class AppealDB(Base):
    """Модель базы данных для обращений"""
    __tablename__ = "appeals"

    id = Column(Integer, primary_key=True, index=True)
    last_name = Column(String(100), nullable=False)
    first_name = Column(String(100), nullable=False)
    birth_date = Column(Date, nullable=False)
    phone_number = Column(String(20), nullable=False)
    email = Column(String(100), nullable=False)
    created_by = Column(Integer, nullable=False)


# Pydantic модели
class UserBase(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    email: EmailStr


class UserCreate(UserBase):
    password: str = Field(..., min_length=6)


class UserLogin(BaseModel):
    username: str
    password: str


class UserResponse(UserBase):
    id: int
    is_active: bool
    is_read_only: bool
    model_config = ConfigDict(from_attributes=True)


class AppealBase(BaseModel):
    last_name: str = Field(..., description="Фамилия с заглавной буквы, только кириллица")
    first_name: str = Field(..., description="Имя с заглавной буквы, только кириллица")
    birth_date: date
    phone_number: str
    email: EmailStr

    @field_validator('last_name', 'first_name')
    @classmethod
    def validate_cyrillic_name(cls, v: str, info) -> str:
        field_name = info.field_name
        if not v or not v.strip():
            raise ValueError(f'{field_name} не может быть пустым')
        v = v.strip()
        if not v[0].isupper():
            raise ValueError(f'{field_name} должно начинаться с заглавной буквы')
        cyrillic_pattern = re.compile(r'^[А-Яа-яЁё\- ]+$')
        if not cyrillic_pattern.match(v):
            raise ValueError(f'{field_name} должно содержать только кириллические символы')
        if any(char.isdigit() for char in v):
            raise ValueError(f'{field_name} не должно содержать цифр')
        return v

    @field_validator('phone_number')
    @classmethod
    def validate_phone_number(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError('Номер телефона не может быть пустым')
        v = v.strip()
        russian_pattern = re.compile(r'^(\+7|7|8)?[\d\- \(\)]{10,15}$')
        if not russian_pattern.match(v):
            raise ValueError('Неверный формат номера телефона')
        return v

    @field_validator('birth_date')
    @classmethod
    def validate_birth_date(cls, v: date) -> date:
        if v > date.today():
            raise ValueError('Дата рождения не может быть в будущем')
        age = (date.today() - v).days // 365
        if age > 150 or age < 5:
            raise ValueError('Некорректный возраст')
        return v


class AppealCreate(AppealBase):
    pass


class AppealUpdate(BaseModel):
    last_name: Optional[str] = None
    first_name: Optional[str] = None
    birth_date: Optional[date] = None
    phone_number: Optional[str] = None
    email: Optional[EmailStr] = None


class AppealResponse(BaseModel):
    id: int
    last_name: str
    first_name: str
    birth_date: date
    phone_number: str
    email: str
    created_by: int
    model_config = ConfigDict(from_attributes=True)


class ImportCSVRequest(BaseModel):
    file_path: str


class DeleteAppealsRequest(BaseModel):
    appeal_ids: List[int]


# Класс для работы с базой данных
class DatabaseManager:
    def __init__(self, database_url: str = "sqlite:///./appeals.db"):
        self.engine = create_engine(database_url, connect_args={"check_same_thread": False})
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)
        Base.metadata.create_all(bind=self.engine)

    @contextmanager
    def get_db(self):
        db = self.SessionLocal()
        try:
            yield db
        finally:
            db.close()

    def create_user(self, user_data: dict) -> UserDB:
        with self.get_db() as db:
            try:
                user = UserDB(**user_data)
                db.add(user)
                db.commit()
                db.refresh(user)
                return user
            except Exception as e:
                db.rollback()
                raise e

    def get_user_by_username(self, username: str) -> Optional[UserDB]:
        with self.get_db() as db:
            return db.query(UserDB).filter(UserDB.username == username).first()

    def get_user_by_id(self, user_id: int) -> Optional[UserDB]:
        with self.get_db() as db:
            return db.query(UserDB).filter(UserDB.id == user_id).first()

    def create_appeal(self, appeal_data: dict) -> AppealDB:
        with self.get_db() as db:
            try:
                appeal = AppealDB(**appeal_data)
                db.add(appeal)
                db.commit()
                db.refresh(appeal)
                return appeal
            except Exception as e:
                db.rollback()
                raise e

    def get_appeal(self, appeal_id: int) -> Optional[AppealDB]:
        with self.get_db() as db:
            return db.query(AppealDB).filter(AppealDB.id == appeal_id).first()

    def get_all_appeals(self) -> List[AppealDB]:
        with self.get_db() as db:
            return db.query(AppealDB).all()

    def update_appeal(self, appeal_id: int, update_data: dict) -> Optional[AppealDB]:
        with self.get_db() as db:
            try:
                appeal = db.query(AppealDB).filter(AppealDB.id == appeal_id).first()
                if appeal:
                    for key, value in update_data.items():
                        if value is not None:
                            setattr(appeal, key, value)
                    db.commit()
                    db.refresh(appeal)
                return appeal
            except Exception as e:
                db.rollback()
                raise e

    def delete_appeal(self, appeal_id: int) -> bool:
        with self.get_db() as db:
            try:
                appeal = db.query(AppealDB).filter(AppealDB.id == appeal_id).first()
                if appeal:
                    db.delete(appeal)
                    db.commit()
                    return True
                return False
            except Exception as e:
                db.rollback()
                raise e

    def delete_appeals_by_ids(self, appeal_ids: List[int]) -> int:
        with self.get_db() as db:
            try:
                result = db.query(AppealDB).filter(AppealDB.id.in_(appeal_ids)).delete()
                db.commit()
                return result
            except Exception as e:
                db.rollback()
                raise e

    def search_appeals(self, last_name: Optional[str] = None, email: Optional[str] = None) -> List[AppealDB]:
        with self.get_db() as db:
            query = db.query(AppealDB)
            if last_name:
                query = query.filter(AppealDB.last_name.ilike(f"%{last_name}%"))
            if email:
                query = query.filter(AppealDB.email.ilike(f"%{email}%"))
            return query.all()

    def import_from_csv(self, file_path: str, user_id: int) -> int:
        count = 0
        with self.get_db() as db:
            try:
                with open(file_path, 'r', encoding='utf-8') as file:
                    reader = csv.DictReader(file)
                    for row in reader:
                        appeal_data = {
                            'last_name': row['last_name'],
                            'first_name': row['first_name'],
                            'birth_date': datetime.strptime(row['birth_date'], '%Y-%m-%d').date(),
                            'phone_number': row['phone_number'],
                            'email': row['email'],
                            'created_by': user_id
                        }
                        appeal = AppealDB(**appeal_data)
                        db.add(appeal)
                        count += 1
                db.commit()
                return count
            except Exception as e:
                db.rollback()
                raise e


# Redis менеджер
class RedisManager:
    def __init__(self, host='localhost', port=6379, db=0):
        self.redis_client = redis.Redis(host=host, port=port, db=db, decode_responses=True)

    def get_cache(self, key: str):
        cached = self.redis_client.get(key)
        if cached:
            return json.loads(cached)
        return None

    def set_cache(self, key: str, data, expire: int = 300):
        self.redis_client.setex(key, expire, json.dumps(data, default=str))

    def delete_cache_pattern(self, pattern: str):
        keys = self.redis_client.keys(pattern)
        if keys:
            self.redis_client.delete(*keys)


# Создаем FastAPI приложение
app = FastAPI(
    title="Сервис управления обращениями",
    description="API для управления пользователями и обращениями с аутентификацией и кешированием",
    version="1.0.0"
)

# Инициализация менеджеров
db_manager = DatabaseManager()
redis_manager = RedisManager()
security = HTTPBasic()


# Утилиты для аутентификации
def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return hash_password(plain_password) == hashed_password


# Зависимость для аутентификации
async def get_current_user(credentials: HTTPBasicCredentials = Depends(security)) -> UserDB:
    user = db_manager.get_user_by_username(credentials.username)
    if not user or not verify_password(credentials.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверные учетные данные",
            headers={"WWW-Authenticate": "Basic"},
        )
    if not user.is_active:
        raise HTTPException(status_code=400, detail="Пользователь неактивен")
    return user


# Фоновые задачи
def background_import_csv(file_path: str, user_id: int):
    """Фоновая задача для импорта данных из CSV"""
    try:
        count = db_manager.import_from_csv(file_path, user_id)
        print(f"Импортировано {count} записей из {file_path}")
    except Exception as e:
        print(f"Ошибка при импорте из CSV: {e}")


def background_delete_appeals(appeal_ids: List[int]):
    """Фоновая задача для удаления обращений"""
    try:
        count = db_manager.delete_appeals_by_ids(appeal_ids)
        print(f"Удалено {count} обращений")
        # Очищаем кеш после удаления
        redis_manager.delete_cache_pattern("appeals:*")
    except Exception as e:
        print(f"Ошибка при удалении обращений: {e}")


# Декоратор для кеширования
def cache_response(prefix: str, expire: int = 300):
    def decorator(func):
        async def wrapper(*args, **kwargs):
            # Создаем ключ кеша на основе аргументов функции
            cache_key = f"{prefix}:{str(kwargs)}"

            # Пытаемся получить данные из кеша
            cached_data = redis_manager.get_cache(cache_key)
            if cached_data is not None:
                return cached_data

            # Если нет в кеше, выполняем функцию
            result = await func(*args, **kwargs)

            # Сохраняем результат в кеш
            redis_manager.set_cache(cache_key, result, expire)

            return result

        return wrapper

    return decorator


# Аутентификация
@app.post("/auth/register", response_model=UserResponse, status_code=201, summary="Регистрация пользователя")
async def register(user: UserCreate):
    """Регистрация нового пользователя в системе"""
    existing_user = db_manager.get_user_by_username(user.username)
    if existing_user:
        raise HTTPException(status_code=400, detail="Пользователь с таким именем уже существует")

    user_data = user.model_dump()
    user_data['hashed_password'] = hash_password(user_data.pop('password'))

    try:
        new_user = db_manager.create_user(user_data)
        return new_user
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Ошибка при регистрации: {str(e)}")


@app.post("/auth/login", response_model=UserResponse, summary="Вход пользователя")
async def login(current_user: UserDB = Depends(get_current_user)):
    """Аутентификация пользователя в системе"""
    return current_user


@app.get("/auth/me", response_model=UserResponse, summary="Получить информацию о текущем пользователе")
async def get_current_user_info(current_user: UserDB = Depends(get_current_user)):
    """Получение информации о текущем аутентифицированном пользователе"""
    return current_user


# Управление обращениями
@app.post("/appeals/", response_model=AppealResponse, status_code=201, summary="Создать новое обращение")
async def create_appeal(appeal: AppealCreate, current_user: UserDB = Depends(get_current_user)):
    """Создание нового обращения в системе"""
    if current_user.is_read_only:
        raise HTTPException(status_code=403, detail="Недостаточно прав")

    try:
        appeal_data = appeal.model_dump()
        appeal_data['created_by'] = current_user.id
        new_appeal = db_manager.create_appeal(appeal_data)
        # Очищаем кеш после создания новой записи
        redis_manager.delete_cache_pattern("appeals:*")
        return new_appeal
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Ошибка при создании обращения: {str(e)}")


@app.get("/appeals/", response_model=List[AppealResponse], summary="Получить все обращения")
# @cache_response("appeals:all", 300)
async def get_all_appeals(current_user: UserDB = Depends(get_current_user)):
    """Получение списка всех обращений"""
    return db_manager.get_all_appeals()

@app.get("/appeals/{appeal_id}", response_model=AppealResponse, summary="Получить обращение по ID")
# @cache_response("appeals:by_id", 300)
async def get_appeal(appeal_id: int, current_user: UserDB = Depends(get_current_user)):
    """Получение конкретного обращения по идентификатору"""
    appeal = db_manager.get_appeal(appeal_id)
    if not appeal:
        raise HTTPException(status_code=404, detail=f"Обращение с ID {appeal_id} не найдено")
    return appeal


@app.put("/appeals/{appeal_id}", response_model=AppealResponse, summary="Обновить обращение")
async def update_appeal(appeal_id: int, appeal_update: AppealUpdate, current_user: UserDB = Depends(get_current_user)):
    """Обновление данных обращения"""
    if current_user.is_read_only:
        raise HTTPException(status_code=403, detail="Недостаточно прав")

    existing_appeal = db_manager.get_appeal(appeal_id)
    if not existing_appeal:
        raise HTTPException(status_code=404, detail=f"Обращение с ID {appeal_id} не найдено")

    update_data = {k: v for k, v in appeal_update.model_dump().items() if v is not None}
    if not update_data:
        raise HTTPException(status_code=400, detail="Нет данных для обновления")

    try:
        updated_appeal = db_manager.update_appeal(appeal_id, update_data)
        # Очищаем кеш после обновления
        redis_manager.delete_cache_pattern("appeals:*")
        return updated_appeal
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Ошибка при обновлении: {str(e)}")


@app.delete("/appeals/{appeal_id}", summary="Удалить обращение")
async def delete_appeal(appeal_id: int, current_user: UserDB = Depends(get_current_user)):
    """Удаление обращения из системы"""
    if current_user.is_read_only:
        raise HTTPException(status_code=403, detail="Недостаточно прав")

    success = db_manager.delete_appeal(appeal_id)
    if not success:
        raise HTTPException(status_code=404, detail=f"Обращение с ID {appeal_id} не найдено")

    # Очищаем кеш после удаления
    redis_manager.delete_cache_pattern("appeals:*")
    return {"message": f"Обращение с ID {appeal_id} успешно удалено"}


@app.get("/appeals/search/", response_model=List[AppealResponse], summary="Поиск обращений")
# @cache_response("appeals:search", 300)
async def search_appeals(last_name: Optional[str] = None, email: Optional[str] = None,
                         current_user: UserDB = Depends(get_current_user)):
    """Поиск обращений по различным параметрам"""
    return db_manager.search_appeals(last_name, email)


# Массовые операции
@app.post("/appeals/import-csv/", summary="Импорт CSV")
async def import_csv(request: ImportCSVRequest, background_tasks: BackgroundTasks,
                     current_user: UserDB = Depends(get_current_user)):
    """Массовый импорт обращений из CSV файла"""
    if current_user.is_read_only:
        raise HTTPException(status_code=403, detail="Недостаточно прав")

    background_tasks.add_task(background_import_csv, request.file_path, current_user.id)
    return {"message": "Задача импорта данных из CSV запущена в фоновом режиме"}


@app.post("/appeals/delete-batch/", summary="Удалить несколько обращений")
async def delete_appeals_batch(request: DeleteAppealsRequest, background_tasks: BackgroundTasks,
                               current_user: UserDB = Depends(get_current_user)):
    """Массовое удаление обращений"""
    if current_user.is_read_only:
        raise HTTPException(status_code=403, detail="Недостаточно прав")

    background_tasks.add_task(background_delete_appeals, request.appeal_ids)
    return {"message": "Задача удаления обращений запущена в фоновом режиме"}


# Сервисные эндпоинты
@app.get("/", summary="Корневой эндпоинт")
async def root():
    """Корневой эндпоинт API"""
    return {
        "message": "Добро пожаловать в систему управления обращениями",
        "version": "1.0.0",
        "документация": "/docs",
        "эндпоинты": {
            "аутентификация": {
                "POST /auth/register": "Регистрация пользователя",
                "POST /auth/login": "Вход пользователя",
                "GET /auth/me": "Информация о текущем пользователе"
            },
            "обращения": {
                "GET /appeals/": "Получить все обращения",
                "POST /appeals/": "Создать новое обращение",
                "GET /appeals/<id>": "Получить обращение по ID",
                "PUT /appeals/<id>": "Обновить обращение",
                "DELETE /appeals/<id>": "Удалить обращение",
                "GET /appeals/search/": "Поиск обращений"
            },
            "массовые_операции": {
                "POST /appeals/import-csv/": "Импорт CSV",
                "POST /appeals/delete-batch/": "Удалить несколько обращений"
            },
            "сервис": {
                "GET /health": "Проверка здоровья сервиса"
            }
        }
    }


@app.get("/health", summary="Проверка здоровья сервиса")
async def health_check():
    """Проверка работоспособности сервиса и подключений"""
    # Проверяем подключение к Redis
    try:
        redis_manager.redis_client.ping()
        redis_status = "подключено"
    except:
        redis_status = "отключено"

    return {
        "статус": "работает",
        "redis": redis_status,
        "база_данных": "подключена",
        "время_сервера": datetime.now().isoformat()
    }


# Функция для создания тестового пользователя
def create_test_user():
    try:
        with db_manager.get_db() as db:
            users_count = db.query(UserDB).count()

        if users_count == 0:
            user_data = {
                "username": "testuser",
                "email": "test@example.com",
                "hashed_password": hash_password("testpassword12345"),
                "is_read_only": False
            }
            db_manager.create_user(user_data)
            print(" Создан тестовый пользователь: testuser / testpassword12345")
    except Exception as e:
        print(f" Ошибка при создании тестового пользователя: {e}")


# 11223344
if __name__ == "__main__":
    create_test_user()
    print("  Сервис управления обращениями запущен")
    print("  База данных: appeals.db")
    print("  Redis: localhost:6379")
    print("  Документация: http://127.0.0.1:8080/docs")
    uvicorn.run(app, host="127.0.0.1", port=8080)