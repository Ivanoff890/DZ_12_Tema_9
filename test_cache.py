# Создайте файл test_cache.py
import requests
import time


def test_caching():
    base_url = "http://127.0.0.1:8080"
    auth = ("testuser", "testpassword12345")

    print("🧪 Тестирование кеширования...")

    # Первый запрос (должен быть медленнее)
    start = time.time()
    response1 = requests.get(f"{base_url}/appeals/", auth=auth)
    time1 = time.time() - start

    # Второй запрос (должен быть быстрее - из кеша)
    start = time.time()
    response2 = requests.get(f"{base_url}/appeals/", auth=auth)
    time2 = time.time() - start

    print(f"️ Время первого запроса: {time1:.3f} сек")
    print(f"⏱ Время второго запроса: {time2:.3f} сек")
    print(f" Ускорение: {time1 / time2:.1f}x")

    if time2 < time1:
        print(" Кеширование работает!")
    else:
        print("️ Кеширование может не работать оптимально")


if __name__ == "__main__":
    test_caching()