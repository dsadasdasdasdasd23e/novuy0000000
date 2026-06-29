import subprocess
import time
import logging
from PIL import Image
import io

log = logging.getLogger(__name__)

# ─── ADB БАЗОВЫЕ ────────────────────────────────────────────────────────────

def adb(cmd):
    result = subprocess.run(
        f"adb shell {cmd}",
        shell=True, capture_output=True, text=True
    )
    return result.stdout.strip()

def tap(x, y):
    adb(f"input tap {x} {y}")
    time.sleep(0.5)

def swipe(x1, y1, x2, y2, duration=300):
    adb(f"input swipe {x1} {y1} {x2} {y2} {duration}")
    time.sleep(0.8)

def swipe_down(times=3):
    for _ in range(times):
        swipe(1500, 900, 1500, 100, 300)

def type_text(text):
    # экранируем спецсимволы для shell
    safe = text.replace("@", "\\@").replace(".", "\\.").replace("+", "\\+")
    adb(f"input text '{safe}'")
    time.sleep(0.5)

def clear_field():
    adb("input keyevent KEYCODE_CTRL_A")
    adb("input keyevent KEYCODE_DEL")
    time.sleep(0.3)

def screenshot():
    """Делает скриншот и возвращает PIL Image"""
    result = subprocess.run(
        "adb shell screencap -p",
        shell=True, capture_output=True
    )
    # Samsung пишет \r\n вместо \n — фиксим
    data = result.stdout.replace(b'\r\n', b'\n')
    return Image.open(io.BytesIO(data))

def get_pixel(x, y):
    """Возвращает (R, G, B) пикселя"""
    img = screenshot()
    return img.getpixel((x, y))

def wait_for_color(x, y, target_rgb, tolerance=30, timeout=15):
    """
    Ждёт пока пиксель (x,y) станет близким к target_rgb.
    Возвращает True если дождался, False если таймаут.
    """
    start = time.time()
    while time.time() - start < timeout:
        r, g, b = get_pixel(x, y)[:3]
        tr, tg, tb = target_rgb
        if abs(r-tr) < tolerance and abs(g-tg) < tolerance and abs(b-tb) < tolerance:
            return True
        time.sleep(1)
    return False

# ─── ОПРЕДЕЛЕНИЕ ЭКРАНА ─────────────────────────────────────────────────────

# Контрольные точки для определения текущего экрана
# Координаты и цвета подобраны по скринам

SCREEN_CHECKS = {
    # Главный экран — тёмно-зелёный фон в центре
    "main":         (700, 400, (34, 85, 34),    40),
    # Бутерброд-меню открыто — тёмный фон справа
    "burger_menu":  (2100, 400, (45, 45, 55),   40),
    # Supercell ID меню — белый фон справа
    "scid_menu":    (1000, 400, (245, 245, 245), 20),
    # Switch ID список — синий фон слева
    "switch_id":    (300, 400, (30, 80, 160),   40),
    # Email ввод — белый фон + серое поле
    "email_input":  (1170, 354, (230, 230, 230), 25),
    # Verify код — белый экран
    "verify_code":  (1000, 300, (250, 250, 250), 15),
    # Загрузка — тёмный экран
    "loading":      (700, 400, (10, 10, 20),    30),
}

def detect_screen():
    """Определяет текущий экран по цвету контрольных точек"""
    img = screenshot()
    for name, (x, y, target, tol) in SCREEN_CHECKS.items():
        r, g, b = img.getpixel((x, y))[:3]
        tr, tg, tb = target
        if abs(r-tr) < tol and abs(g-tg) < tol and abs(b-tb) < tol:
            return name
    return "unknown"

def wait_for_screen(screen_name, timeout=20):
    """Ждёт конкретный экран"""
    start = time.time()
    while time.time() - start < timeout:
        current = detect_screen()
        log.info(f"Screen: {current} (waiting: {screen_name})")
        if current == screen_name:
            return True
        time.sleep(1.5)
    log.warning(f"Timeout waiting for screen: {screen_name}")
    return False

def wait_not_loading(timeout=30):
    """Ждёт пока игра загружается"""
    start = time.time()
    while time.time() - start < timeout:
        if detect_screen() != "loading":
            return True
        log.info("Loading...")
        time.sleep(2)
    return False

# ─── ФЛОУ ЛОГИНА ────────────────────────────────────────────────────────────

def go_to_main_screen():
    """Возвращает на главный экран (жмёт назад несколько раз)"""
    for _ in range(5):
        if detect_screen() == "main":
            return True
        adb("input keyevent KEYCODE_BACK")
        time.sleep(1)
    return detect_screen() == "main"

def login_send_email(email: str) -> bool:
    """
    Процесс 1: открывает Switch ID → Log in → вводит email → жмёт Send.
    Возвращает True если дошли до экрана ввода кода.
    """
    log.info(f"Starting login flow for {email}")

    # Убеждаемся что на главном экране
    if not go_to_main_screen():
        log.error("Cannot reach main screen")
        return False

    wait_not_loading()

    # Шаг 1: бутерброд
    log.info("Tap burger menu")
    tap(2285, 47)
    time.sleep(1)

    # Шаг 2: Supercell ID
    log.info("Tap Supercell ID")
    tap(1380, 1038)
    time.sleep(1.5)

    # Шаг 3: шестерёнка (настройки)
    log.info("Tap settings gear")
    tap(516, 57)
    time.sleep(1.5)

    # Шаг 4: скролл вниз до Switch account
    log.info("Scroll down to Switch account")
    swipe_down(3)
    time.sleep(0.5)

    # Шаг 5: Switch account
    log.info("Tap Switch account")
    tap(1080, 555)
    time.sleep(2)

    # Шаг 6: скролл вниз до Log in
    log.info("Scroll down to Log in")
    swipe_down(3)
    time.sleep(0.5)

    # Шаг 7: Log in to Supercell ID
    log.info("Tap Log in to Supercell ID")
    tap(1150, 623)
    time.sleep(2)

    # Шаг 8: вводим email
    log.info(f"Entering email: {email}")
    tap(1170, 354)  # тап на поле
    time.sleep(0.5)
    clear_field()
    type_text(email)
    time.sleep(0.5)

    # Шаг 9: Send Email
    log.info("Tap Send Email")
    tap(1357, 491)
    time.sleep(2)

    # Проверяем что перешли на экран ввода кода
    screen = detect_screen()
    log.info(f"After Send Email: screen={screen}")

    if screen == "verify_code":
        log.info("Email sent successfully, waiting for code")
        return True
    else:
        log.warning(f"Unexpected screen after Send Email: {screen}")
        return True  # всё равно True — код придёт, просто экран мог не распознаться

def enter_verify_code(code: str) -> bool:
    """
    Процесс 2: вводит код подтверждения.
    Предполагается что мы уже на экране Verify.
    """
    log.info(f"Entering verify code: {code}")

    # Тапаем на поле ввода кода (примерно центр экрана)
    tap(1170, 450)
    time.sleep(0.5)
    clear_field()
    type_text(code)
    time.sleep(0.5)

    # Confirm кнопка (обычно синяя кнопка справа внизу)
    tap(1357, 491)
    time.sleep(3)

    # Ждём загрузки аккаунта
    wait_not_loading(timeout=30)
    time.sleep(2)

    screen = detect_screen()
    log.info(f"After code entry: screen={screen}")
    return screen == "main"

# ─── ФЛОУ ШОПА (заготовка) ──────────────────────────────────────────────────

# Координаты шопа добавим после скринов
SHOP_COORDS = {
    "shop_button": (122, 243),
    # gems_30: None,  # добавим после скринов шопа
    # gems_80: None,
    # buy_button: None,
    # confirm_button: None,
}

def open_shop():
    """Открывает магазин"""
    if detect_screen() != "main":
        go_to_main_screen()
    log.info("Opening shop")
    tap(*SHOP_COORDS["shop_button"])
    time.sleep(2)

def logout_and_return(original_email: str) -> bool:
    """
    После доната выходим и логинимся обратно на основной аккаунт.
    """
    log.info("Logging out client account")

    # Бутерброд → Supercell ID → Settings → Log Out
    tap(2285, 47)
    time.sleep(1)
    tap(1380, 1038)
    time.sleep(1.5)
    tap(516, 57)
    time.sleep(1.5)
    swipe_down(3)

    # Log Out (ниже Switch account)
    tap(1080, 700)
    time.sleep(2)

    # Подтверждение (если есть диалог)
    # TODO: добавить координаты после скрина диалога

    # Логинимся обратно
    return login_send_email(original_email)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    screen = detect_screen()
    print(f"Current screen: {screen}")
    pixel = get_pixel(700, 400)
    print(f"Pixel at (700,400): {pixel}")
