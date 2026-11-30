from datetime import datetime
import time
import sys

try:
    import RPi.GPIO as GPIO
    _GPIO_AVAILABLE = True
except ImportError:
    _GPIO_AVAILABLE = False
    print("⚠️ RPi.GPIO not available. Keyboard fallback will be used.")

USB_VENDOR  = 0x0416
USB_PRODUCT = 0x5011

PIN_BTN_PRINT = 24
GPIO_TIMEOUT  = 30

def _init_gpio():
    if _GPIO_AVAILABLE:
        try:
            GPIO.setmode(GPIO.BCM)
            GPIO.setwarnings(False)
            GPIO.setup(PIN_BTN_PRINT, GPIO.IN, pull_up_down=GPIO.PUD_UP)
            return True
        except Exception as e:
            print(f"⚠️ Hindi ma-initialize ang GPIO Pin {PIN_BTN_PRINT}: {e}")
            return False
    return False

_GPIO_PRINT_AVAILABLE = _init_gpio()

if _GPIO_PRINT_AVAILABLE:
    print(f"✅ Print button listener ready sa Raspberry Pi GPIO Pin {PIN_BTN_PRINT}")

def _wait_for_gpio_button(timeout=GPIO_TIMEOUT):
    print(f"  🔘 Press Physical PRINT button (GPIO {PIN_BTN_PRINT}) to print (or wait {timeout}s to skip)...")
    deadline = time.time() + timeout

    while time.time() < deadline:
        if _GPIO_PRINT_AVAILABLE:
            try:
                _init_gpio()
                if GPIO.input(PIN_BTN_PRINT) == GPIO.LOW:
                    time.sleep(0.05)
                    return True
            except Exception:
                pass
        time.sleep(0.05)
    return False

def _print_via_pyusb_direct(raw_text):
    import usb.core
    import usb.util

    dev = usb.core.find(idVendor=USB_VENDOR, idProduct=USB_PRODUCT)
    if dev is None:
        raise ValueError("USB Printer Device Not Found in PyUSB scan.")

    try:
        if dev.is_kernel_driver_active(0):
            dev.detach_kernel_driver(0)
    except Exception:
        pass

    dev.set_configuration()
    cfg = dev.get_active_configuration()
    intf = cfg[(0, 0)]

    ep_out = usb.util.find_descriptor(
        intf,
        custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT
    )

    if ep_out is None:
        raise ValueError("Could not find OUT Endpoint on USB Printer.")

    ep_out.write(raw_text.encode('latin-1', errors='replace'))
    usb.util.dispose_resources(dev)

def print_to_thermal(student_name, answers, blocks, student_section="", skip_button_wait=False):
    preview(student_name, answers, blocks, student_section)

    if not skip_button_wait:
        print("\n================================")
        if _GPIO_PRINT_AVAILABLE:
            print(f"  Press Physical PRINT button (GPIO Pin {PIN_BTN_PRINT}) to print")
            print(f"  (auto-skip after {GPIO_TIMEOUT}s)")
        else:
            print("  Press P + Enter to print")
            print("  Press Enter only to skip")
        print("================================")

        if _GPIO_PRINT_AVAILABLE:
            pressed = _wait_for_gpio_button()
            if not pressed:
                print("  ⏭️ Print skipped (timeout).")
                return
        else:
            try:
                import msvcrt
                while msvcrt.kbhit():
                    msvcrt.getch()
            except ImportError:
                pass

            key = input("  Press 'P' + Enter to print, or Enter to skip: ").strip().upper()
            if key != "P":
                print("  ⏭️ Print skipped.")
                return

    print("  🖨️ Printing receipt...")

    formatted_name = student_name.strip() if student_name and student_name.strip() else "BLANK / NO NAME"
    formatted_section = student_section.strip() if student_section and student_section.strip() else "BLANK / NO SECTION"

    header_text = (
        "\x1b\x61\x01\x1b\x45\x01" + "LIPA CITY SENIOR HIGH SCHOOL\n" +
        "\x1b\x45\x00" + "================================\n" +
        "\x1b\x61\x00" +
        f"Name   : {formatted_name}\n" +
        f"Section: {formatted_section}\n" +
        f"Date   : {datetime.now().strftime('%B %d, %Y')}\n" +
        "================================\n" +
        "\x1b\x61\x01\x1b\x45\x01" + "EXAM ANSWER SUMMARY\n" +
        "\x1b\x61\x00\x1b\x45\x00" + "================================\n"
    )

    all_nums   = sorted([b['number'] for b in blocks])
    total      = len(all_nums)
    mid        = (total + 1) // 2
    left_nums  = all_nums[:mid]
    right_nums = all_nums[mid:]

    body_text = ""
    for i in range(len(left_nums)):
        left_num = left_nums[i]
        left_ans = answers.get(left_num) or "-"

        if i < len(right_nums):
            right_num = right_nums[i]
            right_ans = answers.get(right_num) or "-"
            body_text += f" {left_num:2}. {left_ans}     {right_num:2}. {right_ans}\n"
        else:
            body_text += f" {left_num:2}. {left_ans}\n"

    footer_text = (
        "================================\n" +
        "\x1b\x61\x01" + "* * * END OF TEST * * *\n\n\n\n\n\x1d\x56\x01"
    )

    full_raw_receipt = header_text + body_text + footer_text

    try:
        from escpos.printer import Usb
        p = Usb(
            USB_VENDOR,
            USB_PRODUCT,
            timeout=0,
            in_ep=0x81,
            out_ep=0x01,
            profile="POS-58"
        )

        p._raw(full_raw_receipt.encode('latin-1', errors='replace'))

        try:
            p.close()
        except Exception:
            pass

        print("✅ Printed successfully via python-escpos!")
        return

    except Exception as e1:
        print(f"⚠️ ESC/POS USB Init Warning ({e1}). Retrying with direct PyUSB kernel detach...")

    try:
        _print_via_pyusb_direct(full_raw_receipt)
        print("✅ Printed successfully via Direct PyUSB!")
    except Exception as e2:
        print(f"⚠️ Printer error: {e2}")
        print("  Receipt displayed in terminal above.")

def preview(student_name, answers, blocks, student_section=""):
    all_nums   = sorted([b['number'] for b in blocks])
    total      = len(all_nums)
    mid        = (total + 1) // 2
    left_nums  = all_nums[:mid]
    right_nums = all_nums[mid:]

    formatted_name = student_name.strip() if student_name and student_name.strip() else "BLANK / NO NAME"
    formatted_section = student_section.strip() if student_section and student_section.strip() else "BLANK / NO SECTION"

    print("\n================================")
    print(" LIPA CITY SENIOR HIGH SCHOOL")
    print("================================")
    print(f"Name   : {formatted_name}")
    print(f"Section: {formatted_section}")
    print(f"Date   : {datetime.now().strftime('%B %d, %Y')}")
    print("================================")
    print("      EXAM ANSWER SUMMARY       ")
    print("================================")

    for i in range(len(left_nums)):
        left_num = left_nums[i]
        left_ans = answers.get(left_num) or "-"

        if i < len(right_nums):
            right_num = right_nums[i]
            right_ans = answers.get(right_num) or "-"
            print(f" {left_num:2}. {left_ans}     {right_num:2}. {right_ans}")
        else:
            print(f" {left_num:2}. {left_ans}")

    print("================================")
    answered = sum(1 for a in answers.values() if a is not None)
    print(f"Answered : {answered} / {total}")
    print("================================")
    print("    * * * END OF TEST * * *     ")
    print("================================\n")

if __name__ == "__main__":
    sample_blocks  = [{"number": i} for i in range(1, 11)]
    sample_answers = {
        1: "A", 2: "B", 3: "C", 4: "D", 5: "A",
        6: "B", 7: None, 8: "C", 9: "A", 10: "D"
    }
    print_to_thermal("Student Name", sample_answers, sample_blocks, "STEM 12-A")
