import ctypes
import datetime
import sys
import threading
import time

import jdatetime
import requests
from PIL import Image, ImageDraw
from plyer import notification
import pystray

MB_ICONINFORMATION = 0x40
MB_TOPMOST = 0x00040000
MB_SETFOREGROUND = 0x00010000

api_url = "https://uiapi2.saapa.ir/api/ebills/PlannedBlackoutsReport"
token = "your token"

bill_id = "شناسه قبض"
alert_time = 10
max_tries = 5
retry_time = 30
recheck_hours = 12

status_text = "در حال بررسی..."
icon_ref = None


def log(message):
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{timestamp}] {message}")


def make_icon_image(color):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, 60, 60), fill=color)
    return img


def set_status(text, color=(30, 160, 80, 255)):
    global status_text
    status_text = text
    if icon_ref:
        icon_ref.icon = make_icon_image(color)
        icon_ref.title = text


def show_popup(title, message):
    def _popup():
        try:
            ctypes.windll.user32.MessageBoxW(
                0, message, title, MB_ICONINFORMATION | MB_TOPMOST | MB_SETFOREGROUND
            )
        except Exception as error:
            log(f"نمایش پاپ‌آپ ناموفق بود: {error}")

    threading.Thread(target=_popup, daemon=True).start()


def send_alert(title, message):
    log(f"ALERT | {title} | {message}")
    try:
        notification.notify(title=title, message=message, timeout=20)
    except Exception as error:
        log(f"ارسال نوتیفیکیشن ناموفق بود: {error}")
    show_popup(title, message)


def get_outage_data():
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    today = jdatetime.date.today()
    from_date = today.strftime("%Y/%m/%d")
    to_date = (today + jdatetime.timedelta(days=5)).strftime("%Y/%m/%d")

    payload = {
        "bill_id": bill_id,
        "from_date": from_date,
        "to_date": to_date,
    }

    try:
        response = requests.post(api_url, json=payload, headers=headers, timeout=15)
    except requests.exceptions.Timeout:
        log("درخواست به سرور تایم‌اوت شد.")
        return None
    except requests.exceptions.ConnectionError:
        log("اتصال به سرور برقرار نشد. اینترنت یا آدرس API را بررسی کنید.")
        return None
    except requests.exceptions.RequestException as error:
        log(f"خطای غیرمنتظره در ارسال درخواست: {error}")
        return None

    if response.status_code == 401:
        log("توکن نامعتبر است یا منقضی شده.")
        return None

    if response.status_code != 200:
        log(f"سرور با کد وضعیت {response.status_code} پاسخ داد.")
        return None

    try:
        return response.json()
    except ValueError:
        log("پاسخ سرور قابل تبدیل به JSON نبود.")
        return None


def get_outage_data_with_retry():
    for attempt in range(1, max_tries + 1):
        log(f"تلاش شماره {attempt} برای دریافت اطلاعات خاموشی...")
        data = get_outage_data()
        if data is not None:
            return data
        if attempt < max_tries:
            log(f"{retry_time} ثانیه صبر می‌کنیم و دوباره تلاش می‌کنیم.")
            time.sleep(retry_time)
    log("همه‌ی تلاش‌ها برای دریافت اطلاعات ناموفق بود.")
    return None


def jalali_to_datetime(date_str, time_str):
    try:
        year, month, day = map(int, date_str.split("/"))
        hour, minute, second = map(int, time_str.split(":"))
        return jdatetime.datetime(year, month, day, hour, minute, second).togregorian()
    except (ValueError, AttributeError) as error:
        log(f"تبدیل تاریخ/زمان با خطا مواجه شد: {error}")
        return None


def sleep_until(target, check_every=30):
    while True:
        remaining = (target - datetime.datetime.now()).total_seconds()
        if remaining <= 0:
            return
        time.sleep(min(remaining, check_every))


def extract_first_outage(data):
    if not isinstance(data, dict):
        log("ساختار پاسخ سرور نامعتبر است.")
        return None

    if data.get("status") != 200:
        message = data.get("message", "بدون پیام")
        log(f"سرور خاموشی‌ای تایید نکرد. پیام سرور: {message}")
        return None

    outages = data.get("data")
    if not outages or not isinstance(outages, list):
        log("خاموشی برنامه‌ریزی‌شده‌ای در این بازه ثبت نشده.")
        return None

    outage = outages[0]
    required_fields = ("outage_date", "outage_time", "outage_stop_time")
    if not all(field in outage for field in required_fields):
        log("پاسخ سرور فیلدهای موردنیاز را ندارد.")
        return None

    return outage


def handle_outage(outage):
    outage_dt = jalali_to_datetime(outage["outage_date"], outage["outage_time"])
    stop_dt = jalali_to_datetime(outage["outage_date"], outage["outage_stop_time"])

    if outage_dt is None or stop_dt is None:
        set_status("خطا در تبدیل تاریخ", (200, 40, 40, 255))
        return

    if outage_dt < datetime.datetime.now():
        set_status("خاموشی برنامه‌ریزی‌شده‌ای ثبت نشده")
        return

    set_status(f"خاموشی بعدی: {outage['outage_date']} ساعت {outage['outage_time']}")
    show_popup(
        "خاموشی برق پیدا شد",
        f"تاریخ: {outage['outage_date']}\nساعت شروع: {outage['outage_time']}\nساعت پایان: {outage['outage_stop_time']}",
    )

    warn_dt = outage_dt - datetime.timedelta(minutes=alert_time)
    if datetime.datetime.now() < warn_dt:
        sleep_until(warn_dt)
        send_alert(
            "هشدار قطعی برق",
            f"{alert_time} دقیقه دیگر برق قطع می‌شود (ساعت {outage['outage_time']})",
        )
        set_status(f"تا {alert_time} دقیقه دیگر برق قطع می‌شود", (200, 160, 30, 255))

    if datetime.datetime.now() < outage_dt:
        sleep_until(outage_dt)
        send_alert(
            "قطعی برق",
            f"همین الان برق قطع می‌شود! تا ساعت {stop_dt.strftime('%H:%M')} برقرار خواهد بود.",
        )
        set_status("در حال حاضر قطعی برق فعال است", (200, 40, 40, 255))


def run_check():
    set_status("در حال بررسی سرور...")
    data = get_outage_data_with_retry()

    if data is None:
        set_status("خطا در دریافت اطلاعات از سرور", (200, 40, 40, 255))
        return

    outage = extract_first_outage(data)
    if outage is None:
        set_status("خاموشی برنامه‌ریزی‌شده‌ای ثبت نشده")
        return

    log(f"خاموشی پیدا شد: {outage['outage_date']} ساعت {outage['outage_time']} تا {outage['outage_stop_time']}")
    handle_outage(outage)


def worker_loop():
    while True:
        run_check()
        sleep_until(datetime.datetime.now() + datetime.timedelta(hours=recheck_hours))


def on_recheck(icon, item):
    threading.Thread(target=run_check, daemon=True).start()


def on_quit(icon, item):
    icon.stop()


def main():
    global icon_ref
    menu = pystray.Menu(
        pystray.MenuItem(lambda item: status_text, None, enabled=False),
        pystray.MenuItem("بررسی مجدد", on_recheck),
        pystray.MenuItem("خروج", on_quit),
    )
    icon_ref = pystray.Icon(
        "PowerOutageAlert",
        make_icon_image((30, 160, 80, 255)),
        "هشدار قطعی برق",
        menu,
    )

    threading.Thread(target=worker_loop, daemon=True).start()
    icon_ref.run()


if __name__ == "__main__":
    main()