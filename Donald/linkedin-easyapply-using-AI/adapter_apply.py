import json
import os
import random
import re
import sys
import time
import traceback
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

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


CAPTCHA_RE = re.compile(r"captcha|verify you are human|i am not a robot|security check", re.I)
OTP_RE = re.compile(r"otp|verification code|one[-\s]?time password|enter code", re.I)
PAYMENT_RE = re.compile(r"payment|credit card|billing|checkout|pay now", re.I)
SUCCESS_RE = re.compile(
    r"application submitted|application sent|your application was sent|you applied|application is complete",
    re.I,
)
PLACEHOLDER_OPTION_RE = re.compile(r"^\s*(select|choose|please select|pick)\b|^\s*--", re.I)
EXPERIENCE_RE = re.compile(r"(\d{1,2})(?:\s*[-to]+\s*(\d{1,2}))?\+?\s+year", re.I)


def emit(payload: Dict[str, Any]) -> None:
    print(json.dumps(payload))
    sys.stdout.flush()


def as_bool(value: Any, default: bool = False) -> bool:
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


def as_int(value: Any, default: int, minimum: int = 1, maximum: int = 100) -> int:
    try:
        parsed = int(value)
    except Exception:
        parsed = default
    return max(minimum, min(parsed, maximum))


def normalize_space(value: Any) -> str:
    text = str(value or "")
    return re.sub(r"\s+", " ", text).strip()


def normalize_token(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", normalize_space(value).lower()).strip()


def split_values(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        result = []
        for item in value:
            text = normalize_space(item)
            if text:
                result.append(text)
        return result
    text = normalize_space(value)
    if not text:
        return []
    parts = re.split(r"[,;\n]", text)
    return [normalize_space(p) for p in parts if normalize_space(p)]


def pick_string(source: Dict[str, Any], *keys: str) -> Optional[str]:
    for key in keys:
        value = source.get(key)
        if isinstance(value, str) and normalize_space(value):
            return normalize_space(value)
    return None


def pick_number_string(source: Dict[str, Any], *keys: str) -> Optional[str]:
    for key in keys:
        value = source.get(key)
        if value is None:
            continue
        try:
            return str(int(float(str(value).strip())))
        except Exception:
            continue
    return None


def pick_number_int(source: Dict[str, Any], *keys: str) -> Optional[int]:
    for key in keys:
        value = source.get(key)
        if value is None:
            continue
        try:
            return int(float(str(value).strip()))
        except Exception:
            continue
    return None


def sleep_jitter(low: float = 0.4, high: float = 0.8) -> None:
    time.sleep(random.uniform(low, high))


def detect_flags(page_text: str) -> Dict[str, bool]:
    text = (page_text or "").lower()
    return {
        "requiresCaptcha": bool(CAPTCHA_RE.search(text)),
        "requiresOtp": bool(OTP_RE.search(text)),
        "paymentStepDetected": bool(PAYMENT_RE.search(text)),
    }


def get_page_text(driver) -> str:
    try:
        return driver.find_element(By.TAG_NAME, "body").text
    except Exception:
        return ""


def scroll_into_view(driver, element) -> None:
    try:
        driver.execute_script(
            "arguments[0].scrollIntoView({block:'center',behavior:'instant'});", element
        )
    except Exception:
        pass


def is_element_enabled(element) -> bool:
    try:
        if not element.is_displayed():
            return False
    except Exception:
        return False

    try:
        disabled_attr = (element.get_attribute("disabled") or "").strip().lower()
        aria_disabled = (element.get_attribute("aria-disabled") or "").strip().lower()
        class_name = (element.get_attribute("class") or "").lower()
        if disabled_attr not in {"", "false", "0"}:
            return False
        if aria_disabled in {"true", "1"}:
            return False
        if "disabled" in class_name and "not-disabled" not in class_name:
            return False
        return True
    except Exception:
        return False


def click_element(driver, element) -> bool:
    try:
        if not is_element_enabled(element):
            return False
        scroll_into_view(driver, element)
        element.click()
        return True
    except Exception:
        try:
            if not is_element_enabled(element):
                return False
            scroll_into_view(driver, element)
            driver.execute_script("arguments[0].click();", element)
            return True
        except Exception:
            return False


def clear_and_type(driver, element, value: str) -> bool:
    text = normalize_space(value)
    if not text:
        return False
    try:
        scroll_into_view(driver, element)
        element.send_keys(Keys.CONTROL + "a")
        element.send_keys(Keys.DELETE)
        element.send_keys(text)
        return True
    except Exception:
        try:
            driver.execute_script("arguments[0].value = '';", element)
            element.send_keys(text)
            return True
        except Exception:
            return False


def element_button_text(element) -> str:
    parts = []
    try:
        parts.append(normalize_space(element.text))
    except Exception:
        pass
    try:
        parts.append(normalize_space(element.get_attribute("aria-label")))
    except Exception:
        pass
    return normalize_space(" ".join(p for p in parts if p))


def is_placeholder_option(text: str) -> bool:
    clean = normalize_space(text)
    if not clean:
        return True
    return bool(PLACEHOLDER_OPTION_RE.search(clean))


def score_option_match(option_text: str, desired_text: str) -> int:
    opt_token = normalize_token(option_text)
    desired_token = normalize_token(desired_text)
    if not opt_token:
        return -1
    if not desired_token:
        return 1 if not is_placeholder_option(option_text) else 0
    if opt_token == desired_token:
        return 100
    if desired_token in opt_token:
        return 85
    if opt_token in desired_token:
        return 80

    yes_words = ["yes", "agree", "i do", "authorized", "eligible", "can"]
    no_words = ["no", "do not", "dont", "not", "decline", "prefer not"]

    if desired_token in {"yes", "y"}:
        if any(word in opt_token for word in yes_words):
            return 70
    if desired_token in {"no", "n"}:
        if any(word in opt_token for word in no_words):
            return 70
    if desired_token == "decline":
        if any(word in opt_token for word in ["decline", "prefer not", "not wish", "dont wish"]):
            return 75

    desired_num = re.search(r"\d+", desired_token)
    option_num = re.search(r"\d+", opt_token)
    if desired_num and option_num:
        diff = abs(int(desired_num.group()) - int(option_num.group()))
        return max(10, 60 - diff)

    return 0


def choose_option_index(option_texts: List[str], desired: Optional[str]) -> Optional[int]:
    if not option_texts:
        return None

    desired_text = normalize_space(desired or "")
    best_idx = None
    best_score = -1

    for idx, option_text in enumerate(option_texts):
        score = score_option_match(option_text, desired_text)
        if is_placeholder_option(option_text):
            score -= 10
        if score > best_score:
            best_score = score
            best_idx = idx

    if best_idx is not None and best_score > 0:
        return best_idx

    for idx, option_text in enumerate(option_texts):
        if not is_placeholder_option(option_text):
            return idx
    return 0


def find_open_modal(driver, timeout_seconds: float = 0.0):
    selectors = [
        ".jobs-easy-apply-modal",
        "div[role='dialog']",
        ".artdeco-modal",
    ]

    if timeout_seconds > 0:
        end_at = time.time() + timeout_seconds
        while time.time() < end_at:
            for selector in selectors:
                try:
                    for modal in driver.find_elements(By.CSS_SELECTOR, selector):
                        if modal.is_displayed():
                            return modal
                except Exception:
                    continue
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


def get_label_for_control(root, control) -> str:
    try:
        control_id = control.get_attribute("id")
        if control_id:
            labels = root.find_elements(By.CSS_SELECTOR, f"label[for='{control_id}']")
            if labels:
                for candidate in labels:
                    text = normalize_space(candidate.text)
                    if text:
                        return text
    except Exception:
        pass

    try:
        parent_label = control.find_element(By.XPATH, "ancestor::label[1]")
        text = normalize_space(parent_label.text)
        if text:
            return text
    except Exception:
        pass

    try:
        question = control.find_element(By.XPATH, "ancestor::div[@data-test-form-element][1]")
        for selector in ["label", "legend", "span"]:
            for node in question.find_elements(By.CSS_SELECTOR, selector):
                text = normalize_space(node.text)
                if text and len(text) > 1 and text.lower() != "required":
                    return text
    except Exception:
        pass

    try:
        fieldset = control.find_element(By.XPATH, "ancestor::fieldset[1]")
        legends = fieldset.find_elements(By.TAG_NAME, "legend")
        if legends:
            text = normalize_space(legends[0].text)
            if text:
                return text
    except Exception:
        pass

    return ""


def split_name(full_name: str) -> Tuple[str, str, str]:
    parts = [p for p in normalize_space(full_name).split(" ") if p]
    if not parts:
        return "", "", ""
    if len(parts) == 1:
        return parts[0], "", ""
    if len(parts) == 2:
        return parts[0], "", parts[1]
    return parts[0], " ".join(parts[1:-1]), parts[-1]


def to_yes_no(value: Optional[Any], default: str = "yes") -> str:
    if value is None:
        return default
    if isinstance(value, bool):
        return "yes" if value else "no"
    normalized = normalize_token(value)
    if normalized in {"yes", "y", "true", "1"}:
        return "yes"
    if normalized in {"no", "n", "false", "0"}:
        return "no"
    if "decline" in normalized or "prefer not" in normalized:
        return "decline"
    if "not" in normalized and "yes" not in normalized:
        return "no"
    return default


def build_answer_bank(
    profile: Dict[str, Any],
    preferences: Dict[str, Any],
    cover_letter: str,
    job: Dict[str, Any],
) -> Dict[str, Any]:
    details = profile.get("personal_details", {}) or {}

    full_name = pick_string(details, "full_name", "name") or ""
    first_name, middle_name, last_name = split_name(full_name)

    first_name = pick_string(details, "first_name") or first_name
    middle_name = pick_string(details, "middle_name") or middle_name
    last_name = pick_string(details, "last_name", "surname", "family_name") or last_name

    email = pick_string(details, "email", "linkedin_email") or ""
    phone = pick_string(details, "phone", "mobile", "phone_number") or ""
    city = pick_string(details, "city", "current_city", "location") or ""
    state = pick_string(details, "state", "province", "region") or ""
    country = pick_string(details, "country") or "United States"
    street = pick_string(details, "street", "address") or ""
    zipcode = pick_string(details, "zipcode", "postal_code", "zip") or ""

    linkedin_url = pick_string(details, "linkedin_url", "linkedin") or ""
    website = pick_string(details, "website", "portfolio", "github") or ""
    headline = pick_string(details, "linkedin_headline", "headline") or ""
    summary = pick_string(details, "linkedin_summary", "summary") or ""

    years_experience = pick_number_string(
        details,
        "years_of_experience",
        "experience_years",
        "experience",
    ) or "3"
    current_experience = pick_number_int(
        details,
        "current_experience",
        "years_of_experience",
        "experience_years",
    )

    desired_salary = pick_number_string(details, "desired_salary", "salary") or pick_number_string(
        preferences,
        "salary_min",
    )
    current_salary = pick_number_string(details, "current_salary", "current_ctc", "present_salary")

    notice_days = pick_number_string(details, "notice_period", "notice_period_days") or "30"
    try:
        notice_days_int = int(notice_days)
    except Exception:
        notice_days_int = 30
    notice_weeks = str(max(1, notice_days_int // 7))
    notice_months = str(max(1, notice_days_int // 30))

    require_visa = to_yes_no(
        pick_string(details, "require_visa", "visa_sponsorship", "need_visa"),
        default="no",
    )
    right_to_work = to_yes_no(
        pick_string(details, "right_to_work", "authorized", "work_authorized"),
        default="yes",
    )
    us_citizenship = to_yes_no(
        pick_string(details, "us_citizenship", "citizenship"),
        default="yes",
    )

    veteran_status = pick_string(details, "veteran_status") or "Decline"
    disability_status = pick_string(details, "disability_status") or "Decline"
    gender = pick_string(details, "gender") or "Decline"

    open_to_remote = to_yes_no(pick_string(details, "open_to_remote"), default="yes")
    open_to_relocate = to_yes_no(pick_string(details, "open_to_relocate"), default="yes")
    open_to_travel = to_yes_no(pick_string(details, "open_to_travel"), default="yes")

    job_location = normalize_space(job.get("location") or "")
    if not job_location:
        job_location = pick_string(preferences, "location") or city or country

    bad_words = split_values(details.get("bad_words") or details.get("job_bad_words"))
    allow_security_clearance = as_bool(details.get("security_clearance"), default=True)
    did_masters = as_bool(details.get("did_masters"), default=False)

    follow_companies = as_bool(details.get("follow_companies"), default=False)
    overwrite_answers = as_bool(details.get("overwrite_previous_answers"), default=False)

    answer_bank = {
        "full_name": full_name,
        "first_name": first_name,
        "middle_name": middle_name,
        "last_name": last_name,
        "email": email,
        "phone": phone,
        "city": city,
        "state": state,
        "country": country,
        "street": street,
        "zipcode": zipcode,
        "linkedin_url": linkedin_url,
        "website": website,
        "headline": headline,
        "summary": summary,
        "cover_letter": normalize_space(cover_letter),
        "years_experience": years_experience,
        "desired_salary": desired_salary or "",
        "current_salary": current_salary or "",
        "notice_days": str(notice_days_int),
        "notice_weeks": notice_weeks,
        "notice_months": notice_months,
        "require_visa": require_visa,
        "right_to_work": right_to_work,
        "us_citizenship": us_citizenship,
        "veteran_status": veteran_status,
        "disability_status": disability_status,
        "gender": gender,
        "open_to_remote": open_to_remote,
        "open_to_relocate": open_to_relocate,
        "open_to_travel": open_to_travel,
        "recent_employer": pick_string(details, "recent_employer", "current_company") or "",
        "job_location": job_location,
        "phone_country_code": pick_string(details, "phone_country_code") or "+1",
        "referral_source": pick_string(details, "referral_source")
        or "LinkedIn automated application assistant",
        "bad_words": [w.lower() for w in bad_words],
        "allow_security_clearance": allow_security_clearance,
        "current_experience": current_experience,
        "did_masters": did_masters,
        "follow_companies": follow_companies,
        "overwrite_answers": overwrite_answers,
    }

    if not answer_bank["full_name"]:
        answer_bank["full_name"] = normalize_space(
            " ".join(
                [
                    answer_bank["first_name"],
                    answer_bank["middle_name"],
                    answer_bank["last_name"],
                ]
            )
        )

    return answer_bank


def infer_answer(
    label: str,
    bank: Dict[str, Any],
    control_type: str,
    input_type: str = "",
    options: Optional[List[str]] = None,
) -> Optional[str]:
    lt = normalize_token(label)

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
    if (
        "authorized" in lt
        or "authorised" in lt
        or "right to work" in lt
        or "eligible" in lt
        or "legally" in lt
    ):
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
        if options and any("decline" in normalize_token(opt) for opt in options):
            return "Decline"
        return "Yes"

    if input_type in {"number", "range"}:
        return bank.get("years_experience")

    return None


def select_option_value(select_el, desired_value: Optional[str]) -> Optional[str]:
    try:
        sel = Select(select_el)
        option_texts = [normalize_space(option.text) for option in sel.options]
        idx = choose_option_index(option_texts, desired_value)
        if idx is None:
            return None
        sel.select_by_index(idx)
        return option_texts[idx]
    except Exception:
        return None


def answer_select_questions(
    driver,
    modal,
    bank: Dict[str, Any],
    audit: List[Dict[str, str]],
) -> int:
    changed = 0
    selects = modal.find_elements(By.XPATH, ".//select")
    for select_el in selects:
        try:
            if not is_element_enabled(select_el):
                continue

            label = get_label_for_control(modal, select_el)
            current_value = ""
            try:
                current_value = normalize_space(Select(select_el).first_selected_option.text)
            except Exception:
                current_value = ""

            if current_value and not is_placeholder_option(current_value) and not bank.get("overwrite_answers"):
                continue

            option_texts = []
            try:
                option_texts = [normalize_space(opt.text) for opt in Select(select_el).options]
            except Exception:
                pass

            desired = infer_answer(label, bank, "select", options=option_texts)
            selected = select_option_value(select_el, desired)
            if selected:
                changed += 1
                audit.append(
                    {
                        "type": "select",
                        "label": label or "Unknown",
                        "answer": selected,
                    }
                )
        except StaleElementReferenceException:
            continue
        except Exception:
            continue

    return changed


def get_radio_option_label(scope, radio) -> str:
    try:
        radio_id = radio.get_attribute("id")
        if radio_id:
            labels = scope.find_elements(By.CSS_SELECTOR, f"label[for='{radio_id}']")
            if labels:
                text = normalize_space(labels[0].text)
                if text:
                    return text
    except Exception:
        pass

    try:
        parent = radio.find_element(By.XPATH, "ancestor::label[1]")
        text = normalize_space(parent.text)
        if text:
            return text
    except Exception:
        pass

    try:
        value = normalize_space(radio.get_attribute("value"))
        if value:
            return value
    except Exception:
        pass

    return "Unknown"


def answer_radio_questions(
    driver,
    modal,
    bank: Dict[str, Any],
    audit: List[Dict[str, str]],
) -> int:
    changed = 0
    radios = modal.find_elements(By.CSS_SELECTOR, "input[type='radio']")

    groups: Dict[str, List[Any]] = {}
    for idx, radio in enumerate(radios):
        try:
            if not is_element_enabled(radio):
                continue
            group_name = normalize_space(radio.get_attribute("name"))
            group_key = group_name or normalize_space(radio.get_attribute("id")) or f"group_{idx}"
            groups.setdefault(group_key, []).append(radio)
        except Exception:
            continue

    for _, group_radios in groups.items():
        try:
            already_selected = any(radio.is_selected() for radio in group_radios)
            if already_selected and not bank.get("overwrite_answers"):
                continue

            container = None
            label = ""
            try:
                container = group_radios[0].find_element(By.XPATH, "ancestor::fieldset[1]")
            except Exception:
                container = modal

            if container is not None:
                try:
                    legends = container.find_elements(By.TAG_NAME, "legend")
                    if legends:
                        label = normalize_space(legends[0].text)
                except Exception:
                    pass

            if not label:
                label = get_label_for_control(modal, group_radios[0])

            option_labels = [get_radio_option_label(modal, radio) for radio in group_radios]
            desired = infer_answer(label, bank, "radio", options=option_labels)
            idx = choose_option_index(option_labels, desired)
            if idx is None:
                continue

            target_radio = group_radios[idx]
            chosen_text = option_labels[idx]

            clicked = False
            try:
                target_id = target_radio.get_attribute("id")
                if target_id:
                    labels = modal.find_elements(By.CSS_SELECTOR, f"label[for='{target_id}']")
                    if labels:
                        clicked = click_element(driver, labels[0])
            except Exception:
                clicked = False

            if not clicked:
                clicked = click_element(driver, target_radio)

            if clicked:
                changed += 1
                audit.append(
                    {
                        "type": "radio",
                        "label": label or "Unknown",
                        "answer": chosen_text,
                    }
                )
        except StaleElementReferenceException:
            continue
        except Exception:
            continue

    return changed


def maybe_select_location_suggestion(element, label: str) -> None:
    lt = normalize_token(label)
    if any(keyword in lt for keyword in ["city", "location", "address"]):
        try:
            time.sleep(0.5)
            element.send_keys(Keys.ARROW_DOWN)
            element.send_keys(Keys.ENTER)
        except Exception:
            pass


def answer_text_inputs(
    driver,
    modal,
    bank: Dict[str, Any],
    audit: List[Dict[str, str]],
) -> int:
    changed = 0
    text_inputs = modal.find_elements(
        By.CSS_SELECTOR,
        "input[type='text'], input[type='email'], input[type='tel'], input[type='number'], input[type='url'], input[type='search']",
    )

    for input_el in text_inputs:
        try:
            if not is_element_enabled(input_el):
                continue

            label = get_label_for_control(modal, input_el)
            input_type = normalize_space(input_el.get_attribute("type")).lower()
            current_value = normalize_space(input_el.get_attribute("value"))
            if current_value and not bank.get("overwrite_answers"):
                continue

            answer = infer_answer(label, bank, "input", input_type=input_type)
            if not answer:
                continue

            if clear_and_type(driver, input_el, answer):
                maybe_select_location_suggestion(input_el, label)
                changed += 1
                audit.append(
                    {
                        "type": "text",
                        "label": label or "Unknown",
                        "answer": normalize_space(answer),
                    }
                )
        except StaleElementReferenceException:
            continue
        except Exception:
            continue

    return changed


def answer_textareas(
    driver,
    modal,
    bank: Dict[str, Any],
    audit: List[Dict[str, str]],
) -> int:
    changed = 0
    textareas = modal.find_elements(By.TAG_NAME, "textarea")
    for text_area in textareas:
        try:
            if not is_element_enabled(text_area):
                continue

            label = get_label_for_control(modal, text_area)
            current_value = normalize_space(text_area.get_attribute("value"))
            if current_value and not bank.get("overwrite_answers"):
                continue

            answer = infer_answer(label, bank, "textarea")
            if not answer:
                continue

            if clear_and_type(driver, text_area, answer):
                changed += 1
                audit.append(
                    {
                        "type": "textarea",
                        "label": label or "Unknown",
                        "answer": normalize_space(answer)[:1200],
                    }
                )
        except StaleElementReferenceException:
            continue
        except Exception:
            continue

    return changed


def should_check_checkbox(checkbox, modal) -> bool:
    try:
        checkbox_id = normalize_space(checkbox.get_attribute("id")).lower()
        if checkbox_id == "follow-company-checkbox":
            return False
    except Exception:
        pass

    label = get_label_for_control(modal, checkbox)
    lt = normalize_token(label)

    if any(word in lt for word in ["newsletter", "marketing", "promotional", "updates", "sms"]):
        return False

    required_attr = normalize_space(checkbox.get_attribute("required")).lower()
    aria_required = normalize_space(checkbox.get_attribute("aria-required")).lower()
    if required_attr in {"true", "required", "1"} or aria_required in {"true", "1"}:
        return True

    if any(word in lt for word in ["agree", "consent", "terms", "privacy", "certify", "acknowledge"]):
        return True

    if "required" in lt:
        return True

    return False


def answer_checkboxes(
    driver,
    modal,
    audit: List[Dict[str, str]],
) -> int:
    changed = 0
    checkboxes = modal.find_elements(By.CSS_SELECTOR, "input[type='checkbox']")
    for checkbox in checkboxes:
        try:
            if not is_element_enabled(checkbox):
                continue
            if checkbox.is_selected():
                continue
            if not should_check_checkbox(checkbox, modal):
                continue

            clicked = False
            try:
                checkbox_id = checkbox.get_attribute("id")
                if checkbox_id:
                    labels = modal.find_elements(By.CSS_SELECTOR, f"label[for='{checkbox_id}']")
                    if labels:
                        clicked = click_element(driver, labels[0])
            except Exception:
                clicked = False

            if not clicked:
                clicked = click_element(driver, checkbox)

            if clicked:
                changed += 1
                audit.append(
                    {
                        "type": "checkbox",
                        "label": get_label_for_control(modal, checkbox) or "Unknown",
                        "answer": "checked",
                    }
                )
        except StaleElementReferenceException:
            continue
        except Exception:
            continue

    return changed


def follow_company_preference(driver, modal, follow_companies: bool) -> bool:
    try:
        inputs = modal.find_elements(
            By.CSS_SELECTOR,
            "input#follow-company-checkbox[type='checkbox'], input[name='followCompany']",
        )
        if not inputs:
            return False
        checkbox = inputs[0]
        selected = checkbox.is_selected()
        if selected == follow_companies:
            return False

        checkbox_id = checkbox.get_attribute("id")
        if checkbox_id:
            labels = modal.find_elements(By.CSS_SELECTOR, f"label[for='{checkbox_id}']")
            if labels and click_element(driver, labels[0]):
                return True

        return click_element(driver, checkbox)
    except Exception:
        return False


def click_today_button(modal, driver) -> bool:
    try:
        buttons = modal.find_elements(By.XPATH, ".//button[contains(@aria-label, 'This is today')]")
        if buttons:
            return click_element(driver, buttons[0])
    except Exception:
        pass
    return False


def upload_resume(modal, resume_path: Optional[str]) -> bool:
    if not resume_path:
        return False
    if not os.path.exists(resume_path):
        return False

    abs_path = os.path.abspath(resume_path)
    file_inputs = modal.find_elements(By.CSS_SELECTOR, "input[type='file']")
    for file_input in file_inputs:
        try:
            file_input.send_keys(abs_path)
            return True
        except Exception:
            continue
    return False


def collect_inline_errors(modal) -> List[str]:
    messages: List[str] = []
    selectors = [
        ".artdeco-inline-feedback--error",
        ".artdeco-inline-feedback__message",
        "[role='alert']",
    ]
    for selector in selectors:
        try:
            for node in modal.find_elements(By.CSS_SELECTOR, selector):
                text = normalize_space(node.text)
                if text:
                    messages.append(text)
        except Exception:
            continue

    unique = []
    seen = set()
    for message in messages:
        key = message.lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(message)
    return unique


def build_modal_signature(modal) -> str:
    chunks = []
    try:
        for selector in ["legend", "label", "h3", "h2", "button"]:
            for node in modal.find_elements(By.CSS_SELECTOR, selector)[:30]:
                text = normalize_space(node.text)
                if text:
                    chunks.append(text)
    except Exception:
        pass

    try:
        for message in collect_inline_errors(modal):
            chunks.append(f"ERROR:{message}")
    except Exception:
        pass

    return " | ".join(chunks)[:2000]


def click_modal_button_by_patterns(driver, modal, patterns: List[str]) -> bool:
    try:
        buttons = modal.find_elements(By.TAG_NAME, "button")
    except Exception:
        return False

    for button in buttons:
        try:
            if not is_element_enabled(button):
                continue
            label = normalize_token(element_button_text(button))
            if not label:
                continue
            for pattern in patterns:
                if pattern in label:
                    if click_element(driver, button):
                        return True
        except Exception:
            continue
    return False


def click_submit(driver, modal) -> bool:
    css_candidates = [
        "button[aria-label*='Submit application']",
        "button[data-easy-apply-submit-button]",
        "button[aria-label*='Submit']",
    ]
    for selector in css_candidates:
        try:
            for button in modal.find_elements(By.CSS_SELECTOR, selector):
                if click_element(driver, button):
                    return True
        except Exception:
            continue

    return click_modal_button_by_patterns(driver, modal, ["submit application", "submit"])


def click_review(driver, modal) -> bool:
    css_candidates = [
        "button[aria-label*='Review your application']",
        "button[aria-label*='Review']",
    ]
    for selector in css_candidates:
        try:
            for button in modal.find_elements(By.CSS_SELECTOR, selector):
                if click_element(driver, button):
                    return True
        except Exception:
            continue

    return click_modal_button_by_patterns(driver, modal, ["review your application", "review"])


def click_next(driver, modal) -> bool:
    css_candidates = [
        "button[aria-label*='Continue to next step']",
        "button[data-easy-apply-next-button]",
        "button[aria-label*='Next']",
        "footer button[aria-label*='Continue']",
    ]
    for selector in css_candidates:
        try:
            for button in modal.find_elements(By.CSS_SELECTOR, selector):
                label = normalize_token(element_button_text(button))
                if "submit" in label:
                    continue
                if click_element(driver, button):
                    return True
        except Exception:
            continue

    return click_modal_button_by_patterns(driver, modal, ["continue to next step", "next", "continue"])


def click_done_button(driver) -> bool:
    selectors = [
        "button[aria-label='Done']",
        "button[aria-label*='Done']",
        "button.artdeco-modal__confirm-dialog-btn",
    ]
    for selector in selectors:
        try:
            for button in driver.find_elements(By.CSS_SELECTOR, selector):
                if click_element(driver, button):
                    return True
        except Exception:
            continue

    modals = driver.find_elements(By.CSS_SELECTOR, "div[role='dialog'], .artdeco-modal")
    for modal in modals:
        if click_modal_button_by_patterns(driver, modal, ["done", "close"]):
            return True
    return False


def discard_application(driver) -> None:
    modal = find_open_modal(driver, timeout_seconds=1.0)
    if modal is None:
        return

    try:
        dismiss_buttons = modal.find_elements(
            By.CSS_SELECTOR,
            "button[aria-label='Dismiss'], button[aria-label*='Close'], button[aria-label*='dismiss']",
        )
        for button in dismiss_buttons:
            if click_element(driver, button):
                sleep_jitter(0.2, 0.4)
                break
    except Exception:
        pass

    modal = find_open_modal(driver, timeout_seconds=1.0) or modal
    if modal is not None:
        click_modal_button_by_patterns(driver, modal, ["discard", "dismiss"])

    for _ in range(2):
        try:
            dialogs = driver.find_elements(By.CSS_SELECTOR, "div[role='dialog'], .artdeco-modal")
            for dialog in dialogs:
                if click_modal_button_by_patterns(driver, dialog, ["discard", "yes", "leave"]):
                    return
        except Exception:
            pass
        sleep_jitter(0.2, 0.4)


def detect_apply_success(driver) -> bool:
    page_text = (driver.page_source or "")
    if SUCCESS_RE.search(page_text):
        return True

    try:
        if re.search(r"\bapplied\b", get_page_text(driver), re.I):
            return True
    except Exception:
        pass

    try:
        buttons = driver.find_elements(By.CSS_SELECTOR, "button.jobs-apply-button, .jobs-s-apply button")
        for button in buttons:
            if "applied" in normalize_token(element_button_text(button)):
                return True
    except Exception:
        pass

    return False


def extract_job_description(driver) -> str:
    selectors = [
        ".jobs-box__html-content",
        ".jobs-description__content",
        ".show-more-less-html__markup",
        ".job-view-layout",
    ]
    for _ in range(3):
        for selector in selectors:
            try:
                text = normalize_space(driver.find_element(By.CSS_SELECTOR, selector).text)
                if len(text) > 40:
                    return text
            except Exception:
                continue
        sleep_jitter(0.3, 0.6)
    return ""


def extract_years_of_experience(text: str) -> int:
    values = []
    for match in EXPERIENCE_RE.finditer(text or ""):
        try:
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else start
            values.append(max(start, end))
        except Exception:
            continue
    return max(values) if values else 0


def evaluate_job_filters(description: str, bank: Dict[str, Any]) -> Optional[str]:
    if not description:
        return None

    lowered = description.lower()

    bad_words = bank.get("bad_words") or []
    for bad_word in bad_words:
        if bad_word and bad_word.lower() in lowered:
            return f"Skipped by profile bad_words filter: '{bad_word}'"

    if not bank.get("allow_security_clearance", True):
        if any(token in lowered for token in ["polygraph", "clearance", "secret clearance"]):
            return "Skipped because security clearance requirement was detected"

    current_experience = bank.get("current_experience")
    if isinstance(current_experience, int) and current_experience >= 0:
        required = extract_years_of_experience(description)
        masters_bonus = 2 if bank.get("did_masters") and "master" in lowered else 0
        if required and required > current_experience + masters_bonus:
            return (
                "Skipped because required experience "
                f"({required}) exceeds profile experience ({current_experience + masters_bonus})"
            )

    return None


def handle_form_step(
    driver,
    modal,
    bank: Dict[str, Any],
    resume_path: Optional[str],
    resume_uploaded: bool,
    answered_questions: List[Dict[str, str]],
) -> Tuple[int, bool, List[str]]:
    changed = 0

    if not resume_uploaded and upload_resume(modal, resume_path):
        resume_uploaded = True
        changed += 1

    changed += answer_select_questions(driver, modal, bank, answered_questions)
    changed += answer_radio_questions(driver, modal, bank, answered_questions)
    changed += answer_text_inputs(driver, modal, bank, answered_questions)
    changed += answer_textareas(driver, modal, bank, answered_questions)
    changed += answer_checkboxes(driver, modal, answered_questions)

    if follow_company_preference(driver, modal, bank.get("follow_companies", False)):
        changed += 1

    if click_today_button(modal, driver):
        changed += 1

    errors = collect_inline_errors(modal)
    return changed, resume_uploaded, errors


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
            buttons = driver.find_elements(By.CSS_SELECTOR, selector)
            for button in buttons:
                if not is_element_enabled(button):
                    continue
                label = normalize_token(element_button_text(button))
                if "easy apply" in label:
                    return button
        except Exception:
            continue

    for selector in selectors:
        try:
            buttons = driver.find_elements(By.CSS_SELECTOR, selector)
            for button in buttons:
                if not is_element_enabled(button):
                    continue
                return button
        except Exception:
            continue

    return None


def login(driver, email: str, password: str) -> None:
    driver.get("https://www.linkedin.com/login")
    WebDriverWait(driver, 25).until(EC.presence_of_element_located((By.ID, "username")))

    username_field = driver.find_element(By.ID, "username")
    password_field = driver.find_element(By.ID, "password")

    username_field.send_keys(Keys.CONTROL + "a")
    username_field.send_keys(email)
    password_field.send_keys(Keys.CONTROL + "a")
    password_field.send_keys(password)

    submit = driver.find_element(By.CSS_SELECTOR, "button[type='submit']")
    submit.click()

    WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    sleep_jitter(2.0, 3.0)

    url = (driver.current_url or "").lower()
    body_text = get_page_text(driver).lower()

    if "checkpoint" in url or "challenge" in url or CAPTCHA_RE.search(body_text) or OTP_RE.search(body_text):
        raise RuntimeError("LinkedIn requested verification after login (captcha/otp/challenge).")

    if "/login" in url and "/feed" not in url and "/jobs" not in url:
        raise RuntimeError("LinkedIn login failed. Check credentials or verify account manually.")


def run_easy_apply(
    driver,
    job: Dict[str, Any],
    profile: Dict[str, Any],
    preferences: Dict[str, Any],
    cover_letter: str,
    resume_path: Optional[str],
    max_steps: int,
) -> Dict[str, Any]:
    job_url = normalize_space(job.get("url"))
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

    answer_bank = build_answer_bank(profile, preferences, cover_letter, job)

    description = extract_job_description(driver)
    skip_reason = evaluate_job_filters(description, answer_bank)
    if skip_reason:
        return {
            "success": False,
            "pageUrl": job_url,
            "message": skip_reason,
        }

    easy_apply_button = find_easy_apply_button(driver)
    if easy_apply_button is None:
        return {
            "success": False,
            "pageUrl": job_url,
            "message": "Easy Apply button not found.",
        }

    button_label = normalize_token(element_button_text(easy_apply_button))
    if "easy apply" not in button_label:
        return {
            "success": False,
            "pageUrl": job_url,
            "message": "Job appears to be external apply, not LinkedIn Easy Apply.",
        }

    if not click_element(driver, easy_apply_button):
        return {
            "success": False,
            "pageUrl": job_url,
            "message": "Failed to click Easy Apply button.",
        }

    modal = find_open_modal(driver, timeout_seconds=8.0)
    if modal is None:
        if detect_apply_success(driver):
            return {
                "success": True,
                "pageUrl": job_url,
                "message": "Application appears submitted without modal.",
            }
        return {
            "success": False,
            "pageUrl": job_url,
            "message": "Could not open Easy Apply modal.",
        }

    answered_questions: List[Dict[str, str]] = []
    seen_errors: List[str] = []
    resume_uploaded = False
    last_signature = ""
    stagnant_loops = 0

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

        modal = find_open_modal(driver, timeout_seconds=2.0)
        if modal is None:
            if detect_apply_success(driver):
                return {
                    "success": True,
                    "pageUrl": job_url,
                    "message": "Application sent.",
                    "answeredQuestions": len(answered_questions),
                }
            break

        before_signature = build_modal_signature(modal)
        changed, resume_uploaded, errors = handle_form_step(
            driver,
            modal,
            answer_bank,
            resume_path,
            resume_uploaded,
            answered_questions,
        )

        for error in errors:
            if error not in seen_errors:
                seen_errors.append(error)

        if click_submit(driver, modal):
            sleep_jitter(1.6, 2.2)
            click_done_button(driver)
            sleep_jitter(0.8, 1.2)
            if detect_apply_success(driver) or find_open_modal(driver, timeout_seconds=1.0) is None:
                return {
                    "success": True,
                    "pageUrl": job_url,
                    "message": "Application sent.",
                    "answeredQuestions": len(answered_questions),
                }

        progressed = False
        modal = find_open_modal(driver, timeout_seconds=1.0) or modal
        if click_review(driver, modal):
            progressed = True
            sleep_jitter(1.0, 1.4)
        elif click_next(driver, modal):
            progressed = True
            sleep_jitter(1.0, 1.4)

        modal_after = find_open_modal(driver, timeout_seconds=1.2)
        after_signature = build_modal_signature(modal_after) if modal_after is not None else ""

        if not progressed and changed == 0:
            stagnant_loops += 1
        elif before_signature == after_signature and changed == 0:
            stagnant_loops += 1
        else:
            stagnant_loops = 0

        last_signature = after_signature or before_signature

        if detect_apply_success(driver):
            return {
                "success": True,
                "pageUrl": job_url,
                "message": "Application sent.",
                "answeredQuestions": len(answered_questions),
            }

        if stagnant_loops >= 3:
            break

    if detect_apply_success(driver):
        return {
            "success": True,
            "pageUrl": job_url,
            "message": "Application sent.",
            "answeredQuestions": len(answered_questions),
        }

    discard_application(driver)

    error_preview = "; ".join(seen_errors[:2])
    if error_preview:
        message = (
            "Could not complete Easy Apply automatically. "
            f"Validation errors: {error_preview}"
        )
    else:
        message = "Could not complete Easy Apply automatically."

    if last_signature:
        message = f"{message} Last step signature captured."

    return {
        "success": False,
        "pageUrl": job_url,
        "message": message,
        "answeredQuestions": len(answered_questions),
    }


def main() -> None:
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
    cover_letter = normalize_space(payload.get("coverLetter") or "")
    resume_path = payload.get("resumeFilePath")
    headless = as_bool(payload.get("headless"), default=True)
    max_steps = as_int(payload.get("maxApplySteps"), default=20, minimum=8, maximum=40)

    job_url = normalize_space(job.get("url"))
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

    driver = None
    try:
        driver = uc.Chrome(options=options)
        login(driver, linkedin_email, linkedin_password)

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
                "timestamp": datetime.utcnow().isoformat() + "Z",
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