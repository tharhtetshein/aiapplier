import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import traceback

from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

try:
    import undetected_chromedriver as uc
except Exception as error:
    print(
        json.dumps(
            {
                "success": False,
                "message": f"Missing dependency undetected_chromedriver: {error}",
            }
        )
    )
    sys.exit(1)


CAPTCHA_RE = re.compile(r"captcha|verify you are human|security check|i am not a robot", re.I)
OTP_RE = re.compile(r"otp|verification code|one[-\s]?time password|enter code", re.I)
PAYMENT_RE = re.compile(r"payment|credit card|billing|checkout|pay now", re.I)
SUCCESS_RE = re.compile(
    r"application submitted|application sent|your application was sent|you applied|application complete",
    re.I,
)
PLACEHOLDER_RE = re.compile(r"^\s*(select|choose|please select|pick)\b|^\s*--", re.I)
EXP_RE = re.compile(r"(\d{1,2})(?:\s*[-to]+\s*(\d{1,2}))?\+?\s+year", re.I)


def emit(payload):
    print(json.dumps(payload))
    sys.stdout.flush()


def detect_chrome_major_version():
    explicit = os.environ.get("CHROME_VERSION_MAIN") or os.environ.get("LINKEDIN_CHROME_VERSION_MAIN")
    if explicit:
        try:
            return int(str(explicit).strip())
        except Exception:
            pass

    if os.name == "nt":
        reg_targets = [
            (r"HKCU\Software\Google\Chrome\BLBeacon", "version"),
            (r"HKLM\Software\Google\Chrome\BLBeacon", "version"),
            (r"HKCU\Software\Microsoft\Edge\BLBeacon", "version"),
            (r"HKLM\Software\Microsoft\Edge\BLBeacon", "version"),
        ]
        for reg_key, reg_value in reg_targets:
            try:
                output = subprocess.check_output(
                    ["reg", "query", reg_key, "/v", reg_value],
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=5,
                )
            except Exception:
                continue
            match = re.search(r"(\d+)\.\d+\.\d+\.\d+", output)
            if match:
                try:
                    return int(match.group(1))
                except Exception:
                    pass

    candidates = []

    for env_key in ["CHROME_PATH", "GOOGLE_CHROME_BIN", "ACTIONBOOK_BROWSER_PATH"]:
        env_value = os.environ.get(env_key)
        if env_value:
            candidates.append(env_value)

    if os.name == "nt":
        candidates.extend(
            [
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files\Chromium\Application\chrome.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            ]
        )
    else:
        for binary_name in ["google-chrome", "chromium-browser", "chromium", "chrome"]:
            resolved = shutil.which(binary_name)
            if resolved:
                candidates.append(resolved)

    seen = set()
    for candidate in candidates:
        if not candidate:
            continue
        normalized = str(candidate).strip().strip('"')
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)

        try:
            output = subprocess.check_output(
                [normalized, "--version"],
                stderr=subprocess.STDOUT,
                text=True,
                timeout=5,
            )
        except Exception:
            continue

        match = re.search(r"(\d+)\.\d+\.\d+\.\d+", output)
        if match:
            try:
                return int(match.group(1))
            except Exception:
                continue
    return None


def create_chrome_driver(options):
    version_main = detect_chrome_major_version()
    if version_main:
        try:
            return uc.Chrome(options=options, version_main=version_main)
        except Exception as error:
            print(
                f"[apply] version_main={version_main} launch failed, retrying default: {error}",
                file=sys.stderr,
            )
    return uc.Chrome(options=options)


def apply_profile_args(options):
    user_data_dir = os.environ.get("LINKEDIN_CHROME_USER_DATA_DIR")
    profile_dir = os.environ.get("LINKEDIN_CHROME_PROFILE_DIR")
    if user_data_dir:
        try:
            os.makedirs(user_data_dir, exist_ok=True)
        except Exception:
            pass
        options.add_argument(f"--user-data-dir={user_data_dir}")
    if profile_dir:
        options.add_argument(f"--profile-directory={profile_dir}")


def as_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "yes", "y", "on"}:
            return True
        if normalized in {"0", "false", "no", "n", "off"}:
            return False
    return default


def as_int(value, default, minimum=1, maximum=100):
    try:
        parsed = int(value)
    except Exception:
        parsed = default
    return max(minimum, min(parsed, maximum))


def clean(value):
    return re.sub(r"\s+", " ", str(value or "")).strip()


def token(value):
    return re.sub(r"[^a-z0-9]+", " ", clean(value).lower()).strip()


def split_values(value):
    if value is None:
        return []
    if isinstance(value, list):
        return [clean(v) for v in value if clean(v)]
    return [clean(v) for v in re.split(r"[,;\n]", clean(value)) if clean(v)]


def pick_string(source, *keys):
    for key in keys:
        value = source.get(key)
        if isinstance(value, str) and clean(value):
            return clean(value)
    return None


def pick_num_string(source, *keys):
    for key in keys:
        value = source.get(key)
        if value is None:
            continue
        try:
            return str(int(float(str(value).strip())))
        except Exception:
            continue
    return None


def pick_num_int(source, *keys):
    for key in keys:
        value = source.get(key)
        if value is None:
            continue
        try:
            return int(float(str(value).strip()))
        except Exception:
            continue
    return None


def yes_no(value, default="yes"):
    if value is None:
        return default
    if isinstance(value, bool):
        return "yes" if value else "no"
    t = token(value)
    if t in {"yes", "y", "true", "1"}:
        return "yes"
    if t in {"no", "n", "false", "0"}:
        return "no"
    if "decline" in t or "prefer not" in t:
        return "decline"
    if "not" in t and "yes" not in t:
        return "no"
    return default


def detect_flags(page_text):
    text = (page_text or "").lower()
    return {
        "requiresCaptcha": bool(CAPTCHA_RE.search(text)),
        "requiresOtp": bool(OTP_RE.search(text)),
        "paymentStepDetected": bool(PAYMENT_RE.search(text)),
    }


def sleep_jitter(low=0.35, high=0.75):
    time.sleep(random.uniform(low, high))


def get_page_text(driver):
    try:
        return driver.find_element(By.TAG_NAME, "body").text
    except Exception:
        return ""


def is_logged_in(driver):
    current_url = (driver.current_url or "").lower()
    if "checkpoint" in current_url or "challenge" in current_url:
        return False
    if "/login" in current_url and "/feed" not in current_url and "/jobs" not in current_url:
        return False

    for selector in ["#username", "input[name='session_key']", "button[type='submit']"]:
        try:
            nodes = driver.find_elements(By.CSS_SELECTOR, selector)
            if any(node.is_displayed() for node in nodes):
                return False
        except Exception:
            continue

    return "/feed" in current_url or "/jobs" in current_url or "linkedin.com" in current_url


def wait_for_manual_verification(driver, timeout_seconds):
    end_time = time.time() + max(30, timeout_seconds)
    while time.time() < end_time:
        if is_logged_in(driver):
            body = get_page_text(driver).lower()
            if not CAPTCHA_RE.search(body) and not OTP_RE.search(body):
                return True
        time.sleep(2)
    return False


def scroll_into_view(driver, element):
    try:
        driver.execute_script(
            "arguments[0].scrollIntoView({block:'center',behavior:'instant'});", element
        )
    except Exception:
        pass


def enabled(element):
    try:
        if not element.is_displayed():
            return False
    except Exception:
        return False
    try:
        disabled = (element.get_attribute("disabled") or "").strip().lower()
        aria = (element.get_attribute("aria-disabled") or "").strip().lower()
        klass = (element.get_attribute("class") or "").lower()
        if disabled not in {"", "false", "0"}:
            return False
        if aria in {"true", "1"}:
            return False
        if "disabled" in klass and "not-disabled" not in klass:
            return False
        return True
    except Exception:
        return False


def click(driver, element):
    try:
        if not enabled(element):
            return False
        scroll_into_view(driver, element)
        element.click()
        return True
    except Exception:
        try:
            if not enabled(element):
                return False
            scroll_into_view(driver, element)
            driver.execute_script("arguments[0].click();", element)
            return True
        except Exception:
            return False


def type_text(driver, element, value):
    text = clean(value)
    if not text:
        return False
    try:
        scroll_into_view(driver, element)
        element.send_keys(Keys.CONTROL + "a")
        element.send_keys(Keys.DELETE)
        element.send_keys(text)
        return True
    except Exception:
        return False


def button_text(element):
    return clean(f"{clean(element.text)} {clean(element.get_attribute('aria-label'))}")


def find_modal(driver, timeout=0.0):
    selectors = [".jobs-easy-apply-modal", "div[role='dialog']", ".artdeco-modal"]
    if timeout > 0:
        end = time.time() + timeout
        while time.time() < end:
            modal = find_modal(driver, 0.0)
            if modal is not None:
                return modal
            sleep_jitter(0.1, 0.2)
        return None

    for selector in selectors:
        try:
            for modal in driver.find_elements(By.CSS_SELECTOR, selector):
                if modal.is_displayed():
                    return modal
        except Exception:
            continue
    return None


def split_name(full_name):
    parts = [p for p in clean(full_name).split(" ") if p]
    if not parts:
        return "", "", ""
    if len(parts) == 1:
        return parts[0], "", ""
    if len(parts) == 2:
        return parts[0], "", parts[1]
    return parts[0], " ".join(parts[1:-1]), parts[-1]


def build_bank(profile, preferences, cover_letter, job):
    details = profile.get("personal_details", {}) or {}
    full_name = pick_string(details, "full_name", "name") or ""
    first_name, middle_name, last_name = split_name(full_name)
    first_name = pick_string(details, "first_name") or first_name
    middle_name = pick_string(details, "middle_name") or middle_name
    last_name = pick_string(details, "last_name", "surname", "family_name") or last_name

    city = pick_string(details, "city", "current_city", "location") or ""
    country = pick_string(details, "country") or "United States"
    job_location = clean(job.get("location") or "") or pick_string(preferences, "location") or city or country

    notice_days = pick_num_string(details, "notice_period", "notice_period_days") or "30"
    try:
        notice_i = int(notice_days)
    except Exception:
        notice_i = 30

    bank = {
        "full_name": full_name,
        "first_name": first_name,
        "middle_name": middle_name,
        "last_name": last_name,
        "email": pick_string(details, "email", "linkedin_email") or "",
        "phone": pick_string(details, "phone", "mobile", "phone_number") or "",
        "city": city,
        "state": pick_string(details, "state", "province", "region") or "",
        "country": country,
        "street": pick_string(details, "street", "address") or "",
        "zipcode": pick_string(details, "zipcode", "postal_code", "zip") or "",
        "job_location": job_location,
        "linkedin_url": pick_string(details, "linkedin_url", "linkedin") or "",
        "website": pick_string(details, "website", "portfolio", "github") or "",
        "headline": pick_string(details, "linkedin_headline", "headline") or "",
        "summary": pick_string(details, "linkedin_summary", "summary") or "",
        "cover_letter": clean(cover_letter),
        "years_experience": pick_num_string(details, "years_of_experience", "experience_years", "experience") or "3",
        "current_experience": pick_num_int(details, "current_experience", "years_of_experience", "experience_years"),
        "desired_salary": pick_num_string(details, "desired_salary", "salary") or pick_num_string(preferences, "salary_min") or "",
        "current_salary": pick_num_string(details, "current_salary", "current_ctc", "present_salary") or "",
        "notice_days": str(notice_i),
        "notice_weeks": str(max(1, notice_i // 7)),
        "notice_months": str(max(1, notice_i // 30)),
        "require_visa": yes_no(pick_string(details, "require_visa", "visa_sponsorship", "need_visa"), default="no"),
        "right_to_work": yes_no(pick_string(details, "right_to_work", "authorized", "work_authorized"), default="yes"),
        "us_citizenship": yes_no(pick_string(details, "us_citizenship", "citizenship"), default="yes"),
        "veteran_status": pick_string(details, "veteran_status") or "Decline",
        "disability_status": pick_string(details, "disability_status") or "Decline",
        "gender": pick_string(details, "gender") or "Decline",
        "open_to_remote": yes_no(pick_string(details, "open_to_remote"), default="yes"),
        "open_to_relocate": yes_no(pick_string(details, "open_to_relocate"), default="yes"),
        "open_to_travel": yes_no(pick_string(details, "open_to_travel"), default="yes"),
        "recent_employer": pick_string(details, "recent_employer", "current_company") or "",
        "phone_country_code": pick_string(details, "phone_country_code") or "+1",
        "referral_source": pick_string(details, "referral_source") or "LinkedIn automated application assistant",
        "bad_words": [w.lower() for w in split_values(details.get("bad_words") or details.get("job_bad_words"))],
        "allow_security_clearance": as_bool(details.get("security_clearance"), default=True),
        "did_masters": as_bool(details.get("did_masters"), default=False),
        "follow_companies": as_bool(details.get("follow_companies"), default=False),
        "overwrite_answers": as_bool(details.get("overwrite_previous_answers"), default=False),
    }
    if not bank["full_name"]:
        bank["full_name"] = clean(f"{bank['first_name']} {bank['middle_name']} {bank['last_name']}")
    return bank


def infer_answer(label, bank, control_type, input_type="", options=None):
    lt = token(label)

    if input_type == "email":
        return bank.get("email")
    if input_type in {"tel", "phone"}:
        return bank.get("phone")

    if "phone country code" in lt:
        return bank.get("phone_country_code")
    if "email" in lt:
        return bank.get("email")
    if "phone" in lt or "mobile" in lt:
        return bank.get("phone")
    if "street" in lt or "address" in lt:
        return bank.get("street") or bank.get("job_location")
    if "city" in lt:
        return bank.get("city") or bank.get("job_location")
    if "state" in lt or "province" in lt or "region" in lt:
        return bank.get("state")
    if "country" in lt:
        return bank.get("country")
    if "zip" in lt or "postal" in lt:
        return bank.get("zipcode")

    if "first name" in lt and "last name" not in lt:
        return bank.get("first_name") or bank.get("full_name")
    if "middle name" in lt:
        return bank.get("middle_name") or bank.get("first_name")
    if "last name" in lt and "first name" not in lt:
        return bank.get("last_name") or bank.get("full_name")
    if "signature" in lt or "legal name" in lt or "full name" in lt:
        return bank.get("full_name")
    if "name" in lt and ("employer" in lt or "company" in lt):
        return bank.get("recent_employer")
    if "name" in lt:
        return bank.get("full_name")

    if "linkedin" in lt:
        return bank.get("linkedin_url")
    if "website" in lt or "portfolio" in lt or "github" in lt or "blog" in lt:
        return bank.get("website")
    if "headline" in lt:
        return bank.get("headline")
    if "summary" in lt and control_type == "textarea":
        return bank.get("summary") or bank.get("cover_letter")
    if "cover" in lt and control_type == "textarea":
        return bank.get("cover_letter") or bank.get("summary")

    if "salary" in lt or "compensation" in lt or "pay" in lt or "ctc" in lt:
        if "current" in lt or "present" in lt:
            return bank.get("current_salary") or bank.get("desired_salary")
        return bank.get("desired_salary")

    if "notice" in lt or "availability" in lt:
        if "month" in lt:
            return bank.get("notice_months")
        if "week" in lt:
            return bank.get("notice_weeks")
        return bank.get("notice_days")

    if "years" in lt or "experience" in lt:
        return bank.get("years_experience")

    if "citizenship" in lt:
        return bank.get("us_citizenship")
    if "authorized" in lt or "authorised" in lt or "right to work" in lt or "eligible" in lt or "legally" in lt:
        return bank.get("right_to_work")
    if "visa" in lt or "sponsor" in lt or "sponsorship" in lt:
        return bank.get("require_visa")

    if "veteran" in lt:
        return bank.get("veteran_status")
    if "disability" in lt or "handicap" in lt:
        return bank.get("disability_status")
    if "gender" in lt or "sex" in lt:
        return bank.get("gender")

    if "remote" in lt:
        return bank.get("open_to_remote")
    if "relocat" in lt:
        return bank.get("open_to_relocate")
    if "travel" in lt:
        return bank.get("open_to_travel")

    if "hear" in lt and ("job" in lt or "position" in lt):
        return bank.get("referral_source")

    if control_type == "textarea":
        return bank.get("cover_letter") or bank.get("summary")
    if control_type in {"radio", "select"}:
        if options and any("decline" in token(opt) for opt in options):
            return "Decline"
        return "Yes"
    if input_type in {"number", "range"}:
        return bank.get("years_experience")
    return None


def is_placeholder(text):
    return bool(PLACEHOLDER_RE.search(clean(text)))


def option_score(option_text, desired_text):
    opt = token(option_text)
    desired = token(desired_text)
    if not opt:
        return -1
    if not desired:
        return 1 if not is_placeholder(option_text) else 0
    if opt == desired:
        return 100
    if desired in opt:
        return 85
    if opt in desired:
        return 80

    if desired in {"yes", "y"} and any(w in opt for w in ["yes", "agree", "i do", "authorized", "eligible"]):
        return 70
    if desired in {"no", "n"} and any(w in opt for w in ["no", "not", "decline", "prefer not"]):
        return 70
    if desired == "decline" and any(w in opt for w in ["decline", "prefer not", "not wish"]):
        return 75

    desired_num = re.search(r"\d+", desired)
    option_num = re.search(r"\d+", opt)
    if desired_num and option_num:
        diff = abs(int(desired_num.group()) - int(option_num.group()))
        return max(10, 60 - diff)
    return 0


def choose_option_index(option_texts, desired):
    if not option_texts:
        return None

    best_idx = None
    best_score = -1
    desired_text = clean(desired or "")

    for idx, option_text in enumerate(option_texts):
        score = option_score(option_text, desired_text)
        if is_placeholder(option_text):
            score -= 10
        if score > best_score:
            best_score = score
            best_idx = idx

    if best_idx is not None and best_score > 0:
        return best_idx

    for idx, option_text in enumerate(option_texts):
        if not is_placeholder(option_text):
            return idx
    return 0


def label_for_control(modal, control):
    try:
        cid = control.get_attribute("id")
        if cid:
            labels = modal.find_elements(By.CSS_SELECTOR, f"label[for='{cid}']")
            for label in labels:
                text = clean(label.text)
                if text:
                    return text
    except Exception:
        pass

    try:
        parent = control.find_element(By.XPATH, "ancestor::label[1]")
        text = clean(parent.text)
        if text:
            return text
    except Exception:
        pass

    try:
        question = control.find_element(By.XPATH, "ancestor::div[@data-test-form-element][1]")
        for selector in ["label", "legend", "span"]:
            for node in question.find_elements(By.CSS_SELECTOR, selector):
                text = clean(node.text)
                if text and text.lower() != "required":
                    return text
    except Exception:
        pass

    try:
        fieldset = control.find_element(By.XPATH, "ancestor::fieldset[1]")
        legends = fieldset.find_elements(By.TAG_NAME, "legend")
        if legends:
            text = clean(legends[0].text)
            if text:
                return text
    except Exception:
        pass
    return ""


def select_by_answer(select_el, desired):
    try:
        sel = Select(select_el)
        options = [clean(opt.text) for opt in sel.options]
        idx = choose_option_index(options, desired)
        if idx is None:
            return None
        sel.select_by_index(idx)
        return options[idx]
    except Exception:
        return None


def answer_selects(driver, modal, bank, audit):
    changed = 0
    for select_el in modal.find_elements(By.XPATH, ".//select"):
        try:
            if not enabled(select_el):
                continue
            label = label_for_control(modal, select_el)
            current = ""
            try:
                current = clean(Select(select_el).first_selected_option.text)
            except Exception:
                current = ""
            if current and not is_placeholder(current) and not bank.get("overwrite_answers"):
                continue
            options = []
            try:
                options = [clean(opt.text) for opt in Select(select_el).options]
            except Exception:
                pass
            desired = infer_answer(label, bank, "select", options=options)
            chosen = select_by_answer(select_el, desired)
            if chosen:
                changed += 1
                audit.append({"type": "select", "label": label or "Unknown", "answer": chosen})
        except StaleElementReferenceException:
            continue
        except Exception:
            continue
    return changed


def radio_option_label(modal, radio):
    try:
        rid = radio.get_attribute("id")
        if rid:
            labels = modal.find_elements(By.CSS_SELECTOR, f"label[for='{rid}']")
            if labels:
                return clean(labels[0].text)
    except Exception:
        pass
    try:
        parent = radio.find_element(By.XPATH, "ancestor::label[1]")
        return clean(parent.text)
    except Exception:
        pass
    return clean(radio.get_attribute("value")) or "Unknown"


def answer_radios(driver, modal, bank, audit):
    changed = 0
    radios = modal.find_elements(By.CSS_SELECTOR, "input[type='radio']")
    groups = {}
    for idx, radio in enumerate(radios):
        try:
            if not enabled(radio):
                continue
            key = clean(radio.get_attribute("name")) or clean(radio.get_attribute("id")) or f"group_{idx}"
            groups.setdefault(key, []).append(radio)
        except Exception:
            continue

    for _, group in groups.items():
        try:
            if any(r.is_selected() for r in group) and not bank.get("overwrite_answers"):
                continue
            label = ""
            try:
                fieldset = group[0].find_element(By.XPATH, "ancestor::fieldset[1]")
                legends = fieldset.find_elements(By.TAG_NAME, "legend")
                if legends:
                    label = clean(legends[0].text)
            except Exception:
                pass
            if not label:
                label = label_for_control(modal, group[0])

            options = [radio_option_label(modal, radio) for radio in group]
            desired = infer_answer(label, bank, "radio", options=options)
            idx = choose_option_index(options, desired)
            if idx is None:
                continue
            target = group[idx]
            chosen = options[idx]
            clicked = False
            try:
                rid = target.get_attribute("id")
                if rid:
                    labels = modal.find_elements(By.CSS_SELECTOR, f"label[for='{rid}']")
                    if labels:
                        clicked = click(driver, labels[0])
            except Exception:
                clicked = False
            if not clicked:
                clicked = click(driver, target)
            if clicked:
                changed += 1
                audit.append({"type": "radio", "label": label or "Unknown", "answer": chosen})
        except StaleElementReferenceException:
            continue
        except Exception:
            continue
    return changed


def try_pick_location(input_el, label):
    lt = token(label)
    if any(w in lt for w in ["city", "location", "address"]):
        try:
            time.sleep(0.5)
            input_el.send_keys(Keys.ARROW_DOWN)
            input_el.send_keys(Keys.ENTER)
        except Exception:
            pass


def answer_inputs(driver, modal, bank, audit):
    changed = 0
    selector = (
        "input[type='text'], input[type='email'], input[type='tel'], input[type='number'], "
        "input[type='url'], input[type='search']"
    )
    for input_el in modal.find_elements(By.CSS_SELECTOR, selector):
        try:
            if not enabled(input_el):
                continue
            label = label_for_control(modal, input_el)
            input_type = clean(input_el.get_attribute("type")).lower()
            current = clean(input_el.get_attribute("value"))
            if current and not bank.get("overwrite_answers"):
                continue
            answer = infer_answer(label, bank, "input", input_type=input_type)
            if not answer:
                continue
            if type_text(driver, input_el, answer):
                try_pick_location(input_el, label)
                changed += 1
                audit.append({"type": "text", "label": label or "Unknown", "answer": clean(answer)})
        except StaleElementReferenceException:
            continue
        except Exception:
            continue
    return changed


def answer_textareas(driver, modal, bank, audit):
    changed = 0
    for area in modal.find_elements(By.TAG_NAME, "textarea"):
        try:
            if not enabled(area):
                continue
            label = label_for_control(modal, area)
            current = clean(area.get_attribute("value"))
            if current and not bank.get("overwrite_answers"):
                continue
            answer = infer_answer(label, bank, "textarea")
            if not answer:
                continue
            if type_text(driver, area, answer):
                changed += 1
                audit.append({"type": "textarea", "label": label or "Unknown", "answer": clean(answer)[:1200]})
        except StaleElementReferenceException:
            continue
        except Exception:
            continue
    return changed


def should_check_checkbox(checkbox, modal):
    try:
        cid = clean(checkbox.get_attribute("id")).lower()
        if cid == "follow-company-checkbox":
            return False
    except Exception:
        pass
    lt = token(label_for_control(modal, checkbox))
    if any(w in lt for w in ["newsletter", "marketing", "promotional", "updates", "sms"]):
        return False
    required = clean(checkbox.get_attribute("required")).lower()
    aria = clean(checkbox.get_attribute("aria-required")).lower()
    if required in {"true", "required", "1"} or aria in {"true", "1"}:
        return True
    if any(w in lt for w in ["agree", "consent", "terms", "privacy", "certify", "acknowledge", "required"]):
        return True
    return False


def answer_checkboxes(driver, modal, audit):
    changed = 0
    for checkbox in modal.find_elements(By.CSS_SELECTOR, "input[type='checkbox']"):
        try:
            if not enabled(checkbox) or checkbox.is_selected():
                continue
            if not should_check_checkbox(checkbox, modal):
                continue
            clicked = False
            try:
                cid = checkbox.get_attribute("id")
                if cid:
                    labels = modal.find_elements(By.CSS_SELECTOR, f"label[for='{cid}']")
                    if labels:
                        clicked = click(driver, labels[0])
            except Exception:
                clicked = False
            if not clicked:
                clicked = click(driver, checkbox)
            if clicked:
                changed += 1
                audit.append({"type": "checkbox", "label": label_for_control(modal, checkbox) or "Unknown", "answer": "checked"})
        except StaleElementReferenceException:
            continue
        except Exception:
            continue
    return changed


def upload_resume(modal, resume_path):
    if not resume_path or not os.path.exists(resume_path):
        return False
    resume_abs = os.path.abspath(resume_path)
    for file_input in modal.find_elements(By.CSS_SELECTOR, "input[type='file']"):
        try:
            file_input.send_keys(resume_abs)
            return True
        except Exception:
            continue
    return False


def set_follow_company(driver, modal, follow_companies):
    try:
        checkboxes = modal.find_elements(
            By.CSS_SELECTOR,
            "input#follow-company-checkbox[type='checkbox'], input[name='followCompany']",
        )
        if not checkboxes:
            return False
        checkbox = checkboxes[0]
        if checkbox.is_selected() == follow_companies:
            return False
        cid = checkbox.get_attribute("id")
        if cid:
            labels = modal.find_elements(By.CSS_SELECTOR, f"label[for='{cid}']")
            if labels and click(driver, labels[0]):
                return True
        return click(driver, checkbox)
    except Exception:
        return False


def click_today(modal, driver):
    try:
        buttons = modal.find_elements(By.XPATH, ".//button[contains(@aria-label, 'This is today')]")
        if buttons:
            return click(driver, buttons[0])
    except Exception:
        pass
    return False


def inline_errors(modal):
    errors = []
    for selector in [".artdeco-inline-feedback--error", ".artdeco-inline-feedback__message", "[role='alert']"]:
        try:
            for node in modal.find_elements(By.CSS_SELECTOR, selector):
                text = clean(node.text)
                if text:
                    errors.append(text)
        except Exception:
            continue
    unique = []
    seen = set()
    for err in errors:
        key = err.lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(err)
    return unique


def modal_signature(modal):
    chunks = []
    try:
        for selector in ["legend", "label", "h3", "h2", "button"]:
            for node in modal.find_elements(By.CSS_SELECTOR, selector)[:30]:
                text = clean(node.text)
                if text:
                    chunks.append(text)
    except Exception:
        pass
    for err in inline_errors(modal):
        chunks.append(f"ERROR:{err}")
    return " | ".join(chunks)[:2000]


def click_modal_patterns(driver, modal, patterns):
    try:
        buttons = modal.find_elements(By.TAG_NAME, "button")
    except Exception:
        return False
    for button in buttons:
        try:
            if not enabled(button):
                continue
            text = token(button_text(button))
            if not text:
                continue
            for pattern in patterns:
                if pattern in text and click(driver, button):
                    return True
        except Exception:
            continue
    return False


def click_submit(driver, modal):
    for selector in [
        "button[aria-label*='Submit application']",
        "button[data-easy-apply-submit-button]",
        "button[aria-label*='Submit']",
    ]:
        try:
            for button in modal.find_elements(By.CSS_SELECTOR, selector):
                if click(driver, button):
                    return True
        except Exception:
            continue
    return click_modal_patterns(driver, modal, ["submit application", "submit"])


def click_review(driver, modal):
    for selector in ["button[aria-label*='Review your application']", "button[aria-label*='Review']"]:
        try:
            for button in modal.find_elements(By.CSS_SELECTOR, selector):
                if click(driver, button):
                    return True
        except Exception:
            continue
    return click_modal_patterns(driver, modal, ["review your application", "review"])


def click_next(driver, modal):
    for selector in [
        "button[aria-label*='Continue to next step']",
        "button[data-easy-apply-next-button]",
        "button[aria-label*='Next']",
        "footer button[aria-label*='Continue']",
    ]:
        try:
            for button in modal.find_elements(By.CSS_SELECTOR, selector):
                if "submit" in token(button_text(button)):
                    continue
                if click(driver, button):
                    return True
        except Exception:
            continue
    return click_modal_patterns(driver, modal, ["continue to next step", "next", "continue"])


def click_done(driver):
    for selector in ["button[aria-label='Done']", "button[aria-label*='Done']", "button.artdeco-modal__confirm-dialog-btn"]:
        try:
            for button in driver.find_elements(By.CSS_SELECTOR, selector):
                if click(driver, button):
                    return True
        except Exception:
            continue
    for modal in driver.find_elements(By.CSS_SELECTOR, "div[role='dialog'], .artdeco-modal"):
        if click_modal_patterns(driver, modal, ["done", "close"]):
            return True
    return False


def discard_application(driver):
    modal = find_modal(driver, timeout=1.0)
    if modal is None:
        return
    try:
        dismissers = modal.find_elements(
            By.CSS_SELECTOR,
            "button[aria-label='Dismiss'], button[aria-label*='Close'], button[aria-label*='dismiss']",
        )
        for button in dismissers:
            if click(driver, button):
                sleep_jitter(0.2, 0.4)
                break
    except Exception:
        pass

    modal = find_modal(driver, timeout=1.0) or modal
    click_modal_patterns(driver, modal, ["discard", "dismiss"])

    for _ in range(2):
        try:
            for dialog in driver.find_elements(By.CSS_SELECTOR, "div[role='dialog'], .artdeco-modal"):
                if click_modal_patterns(driver, dialog, ["discard", "yes", "leave"]):
                    return
        except Exception:
            pass
        sleep_jitter(0.2, 0.4)


def detect_success(driver):
    if SUCCESS_RE.search(driver.page_source or ""):
        return True
    try:
        if re.search(r"\bapplied\b", get_page_text(driver), re.I):
            return True
    except Exception:
        pass
    try:
        buttons = driver.find_elements(By.CSS_SELECTOR, "button.jobs-apply-button, .jobs-s-apply button")
        for button in buttons:
            if "applied" in token(button_text(button)):
                return True
    except Exception:
        pass
    return False


def extract_description(driver):
    selectors = [
        ".jobs-box__html-content",
        ".jobs-description__content",
        ".show-more-less-html__markup",
        ".job-view-layout",
    ]
    for _ in range(3):
        for selector in selectors:
            try:
                text = clean(driver.find_element(By.CSS_SELECTOR, selector).text)
                if len(text) > 40:
                    return text
            except Exception:
                continue
        sleep_jitter(0.25, 0.55)
    return ""


def required_experience(text):
    values = []
    for match in EXP_RE.finditer(text or ""):
        try:
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else start
            values.append(max(start, end))
        except Exception:
            continue
    return max(values) if values else 0


def skip_reason(description, bank):
    if not description:
        return None
    lower = description.lower()

    for word in bank.get("bad_words") or []:
        if word and word.lower() in lower:
            return f"Skipped by bad_words filter: '{word}'"

    if not bank.get("allow_security_clearance", True):
        if any(term in lower for term in ["polygraph", "clearance", "secret clearance"]):
            return "Skipped because security-clearance requirement was detected"

    current_exp = bank.get("current_experience")
    if isinstance(current_exp, int) and current_exp >= 0:
        req = required_experience(description)
        bonus = 2 if bank.get("did_masters") and "master" in lower else 0
        if req and req > current_exp + bonus:
            return f"Skipped because required experience ({req}) exceeds profile experience ({current_exp + bonus})"
    return None


def find_easy_apply_button(driver):
    selectors = [
        "button.jobs-apply-button",
        "button[aria-label*='Easy Apply']",
        "button[data-control-name='jobdetails_topcard_inapply']",
        ".jobs-apply-button--top-card button",
        ".jobs-s-apply button",
    ]
    for selector in selectors:
        try:
            for button in driver.find_elements(By.CSS_SELECTOR, selector):
                if not enabled(button):
                    continue
                if "easy apply" in token(button_text(button)):
                    return button
        except Exception:
            continue

    for selector in selectors:
        try:
            for button in driver.find_elements(By.CSS_SELECTOR, selector):
                if enabled(button):
                    return button
        except Exception:
            continue
    return None


def handle_step(driver, modal, bank, resume_path, resume_uploaded, answered):
    changed = 0

    if not resume_uploaded and upload_resume(modal, resume_path):
        resume_uploaded = True
        changed += 1

    changed += answer_selects(driver, modal, bank, answered)
    changed += answer_radios(driver, modal, bank, answered)
    changed += answer_inputs(driver, modal, bank, answered)
    changed += answer_textareas(driver, modal, bank, answered)
    changed += answer_checkboxes(driver, modal, answered)

    if set_follow_company(driver, modal, bank.get("follow_companies", False)):
        changed += 1
    if click_today(modal, driver):
        changed += 1

    return changed, resume_uploaded, inline_errors(modal)


def login(driver, email, password, headless):
    driver.get("https://www.linkedin.com/feed/")
    WebDriverWait(driver, 25).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    if is_logged_in(driver):
        return

    driver.get("https://www.linkedin.com/login")
    WebDriverWait(driver, 25).until(EC.presence_of_element_located((By.ID, "username")))

    user_field = driver.find_element(By.ID, "username")
    pass_field = driver.find_element(By.ID, "password")
    user_field.send_keys(Keys.CONTROL + "a")
    user_field.send_keys(email)
    pass_field.send_keys(Keys.CONTROL + "a")
    pass_field.send_keys(password)
    driver.find_element(By.CSS_SELECTOR, "button[type='submit']").click()

    WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    sleep_jitter(2.0, 3.0)

    url = (driver.current_url or "").lower()
    body = get_page_text(driver).lower()
    if is_logged_in(driver):
        return

    if "checkpoint" in url or "challenge" in url or CAPTCHA_RE.search(body) or OTP_RE.search(body):
        if not headless:
            timeout_seconds = as_int(
                os.environ.get("LINKEDIN_MANUAL_LOGIN_TIMEOUT_SECONDS"),
                default=180,
                minimum=30,
                maximum=1800,
            )
            if wait_for_manual_verification(driver, timeout_seconds):
                return
        raise RuntimeError("LinkedIn requested verification after login (captcha/otp/challenge).")
    if "/login" in url and "/feed" not in url and "/jobs" not in url:
        raise RuntimeError("LinkedIn login failed. Check credentials or verify account manually.")


def run_easy_apply(driver, job, profile, preferences, cover_letter, resume_path, max_steps):
    job_url = clean(job.get("url"))
    driver.get(job_url)
    WebDriverWait(driver, 25).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    sleep_jitter(1.8, 2.4)

    flags = detect_flags(driver.page_source)
    if flags["requiresCaptcha"] or flags["requiresOtp"] or flags["paymentStepDetected"]:
        return {
            "success": False,
            "pageUrl": job_url,
            **flags,
            "message": "Verification or payment gate detected before apply flow.",
        }

    bank = build_bank(profile, preferences, cover_letter, job)
    description = extract_description(driver)
    reason = skip_reason(description, bank)
    if reason:
        return {"success": False, "pageUrl": job_url, "message": reason}

    easy_apply_button = find_easy_apply_button(driver)
    if easy_apply_button is None:
        return {"success": False, "pageUrl": job_url, "message": "Easy Apply button not found."}

    if "easy apply" not in token(button_text(easy_apply_button)):
        return {
            "success": False,
            "pageUrl": job_url,
            "message": "Job appears to be external apply, not LinkedIn Easy Apply.",
        }

    if not click(driver, easy_apply_button):
        return {"success": False, "pageUrl": job_url, "message": "Failed to click Easy Apply button."}

    modal = find_modal(driver, timeout=8.0)
    if modal is None:
        if detect_success(driver):
            return {"success": True, "pageUrl": job_url, "message": "Application appears submitted without modal."}
        return {"success": False, "pageUrl": job_url, "message": "Could not open Easy Apply modal."}

    answered = []
    seen_errors = []
    resume_uploaded = False
    last_sig = ""
    stale_loops = 0

    for _ in range(max_steps):
        flags = detect_flags(driver.page_source)
        if flags["requiresCaptcha"] or flags["requiresOtp"] or flags["paymentStepDetected"]:
            discard_application(driver)
            return {
                "success": False,
                "pageUrl": job_url,
                **flags,
                "message": "Verification or payment gate detected during apply flow.",
            }

        modal = find_modal(driver, timeout=2.0)
        if modal is None:
            if detect_success(driver):
                return {"success": True, "pageUrl": job_url, "message": "Application sent.", "answeredQuestions": len(answered)}
            break

        before = modal_signature(modal)
        changed, resume_uploaded, errors = handle_step(driver, modal, bank, resume_path, resume_uploaded, answered)
        for err in errors:
            if err not in seen_errors:
                seen_errors.append(err)

        if click_submit(driver, modal):
            sleep_jitter(1.6, 2.2)
            click_done(driver)
            sleep_jitter(0.8, 1.2)
            if detect_success(driver) or find_modal(driver, timeout=1.0) is None:
                return {"success": True, "pageUrl": job_url, "message": "Application sent.", "answeredQuestions": len(answered)}

        progressed = False
        modal = find_modal(driver, timeout=1.0) or modal
        if click_review(driver, modal):
            progressed = True
            sleep_jitter(1.0, 1.4)
        elif click_next(driver, modal):
            progressed = True
            sleep_jitter(1.0, 1.4)

        after_modal = find_modal(driver, timeout=1.2)
        after = modal_signature(after_modal) if after_modal is not None else ""
        if (not progressed and changed == 0) or (before == after and changed == 0):
            stale_loops += 1
        else:
            stale_loops = 0
        last_sig = after or before

        if detect_success(driver):
            return {"success": True, "pageUrl": job_url, "message": "Application sent.", "answeredQuestions": len(answered)}
        if stale_loops >= 3:
            break

    if detect_success(driver):
        return {"success": True, "pageUrl": job_url, "message": "Application sent.", "answeredQuestions": len(answered)}

    discard_application(driver)
    preview = "; ".join(seen_errors[:2])
    message = "Could not complete Easy Apply automatically."
    if preview:
        message = f"{message} Validation errors: {preview}"
    if last_sig:
        message = f"{message} Last step signature captured."
    return {"success": False, "pageUrl": job_url, "message": message, "answeredQuestions": len(answered)}


def main():
    raw = sys.stdin.read()
    if not raw.strip():
        emit({"success": False, "message": "No input payload provided."})
        return

    try:
        payload = json.loads(raw)
    except Exception as error:
        emit({"success": False, "message": f"Invalid input payload: {error}"})
        return

    job = payload.get("job", {}) or {}
    profile = payload.get("profile", {}) or {}
    preferences = payload.get("preferences", {}) or {}
    details = profile.get("personal_details", {}) or {}

    cover_letter = clean(payload.get("coverLetter") or "")
    resume_path = payload.get("resumeFilePath")
    headless = as_bool(payload.get("headless"), default=True)
    max_steps = as_int(payload.get("maxApplySteps"), default=20, minimum=8, maximum=40)

    job_url = clean(job.get("url"))
    linkedin_email = pick_string(details, "linkedin_email", "email")
    linkedin_password = pick_string(details, "linkedin_password", "password")

    if not linkedin_email or not linkedin_password:
        emit(
            {
                "success": False,
                "pageUrl": job_url,
                "message": "Missing linkedin_email/linkedin_password in personal details.",
            }
        )
        return
    if not job_url:
        emit({"success": False, "message": "Missing job URL."})
        return

    options = uc.ChromeOptions()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--no-sandbox")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--disable-notifications")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--lang=en-US,en")
    apply_profile_args(options)

    driver = None
    try:
        driver = create_chrome_driver(options)
        login(driver, linkedin_email, linkedin_password, headless)

        login_flags = detect_flags(driver.page_source)
        if login_flags["requiresCaptcha"] or login_flags["requiresOtp"]:
            emit(
                {
                    "success": False,
                    "pageUrl": job_url,
                    **login_flags,
                    "message": "LinkedIn requested verification after login.",
                }
            )
            return

        result = run_easy_apply(
            driver=driver,
            job=job,
            profile=profile,
            preferences=preferences,
            cover_letter=cover_letter,
            resume_path=resume_path,
            max_steps=max_steps,
        )
        emit(result)
    except Exception as error:
        emit(
            {
                "success": False,
                "pageUrl": job_url,
                "message": f"Python apply script error: {error}",
                "traceback": traceback.format_exc(),
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        )
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass


if __name__ == "__main__":
    main()
