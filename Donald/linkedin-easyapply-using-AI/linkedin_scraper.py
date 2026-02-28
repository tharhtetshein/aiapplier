"""
LinkedIn job scraper using Selenium.
Reads JSON from stdin:
{
  email, password, jobTitles, location, maxJobs,
  headless, fetchDescriptions, easyApplyOnly, sortBy, datePosted
}
Writes JSON to stdout: { jobs: [...] } or { error: ... }
"""

import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
import traceback
from urllib.parse import urlencode, urlparse, urlunparse

from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

try:
    import undetected_chromedriver as uc
except Exception as error:
    print(json.dumps({"error": f"Missing dependency undetected_chromedriver: {error}"}))
    sys.exit(1)


CARD_SELECTORS = [
    "li[data-occludable-job-id]",
    "li.jobs-search-results__list-item",
    "li.scaffold-layout__list-item",
    ".job-card-list",
    ".base-card",
]
TITLE_SELECTORS = [
    "a.job-card-list__title--link",
    "a.job-card-list__title",
    "a.base-card__full-link",
    "h3 a",
    "a[data-control-id]",
]
COMPANY_SELECTORS = [
    ".job-card-container__company-name",
    ".job-card-container__primary-description",
    "a.job-card-container__company-name",
    "span.job-card-container__primary-description",
    "h4.base-search-card__subtitle",
]
LOCATION_SELECTORS = [
    ".job-card-container__metadata-item",
    "li.job-card-container__metadata-item",
    ".job-search-card__location",
]
SNIPPET_SELECTORS = [
    ".job-card-list__description-snippet",
    ".artdeco-entity-lockup__caption",
]
DESCRIPTION_SELECTORS = [
    ".jobs-description__content",
    ".jobs-box__html-content",
    ".show-more-less-html__markup",
    ".job-view-layout",
    "[class*='description']",
]
POSTED_SELECTORS = [
    ".jobs-unified-top-card__posted-date",
    ".job-details-jobs-unified-top-card__tertiary-description-container",
]
VERIFICATION_RE = re.compile(
    r"captcha|verify you are human|challenge|security check|one[-\s]?time password",
    re.IGNORECASE,
)
JOB_ID_RE = re.compile(r"/jobs/view/(\d+)")
EXPERIENCE_RE = re.compile(r"(\d{1,2})(?:\s*[-to]+\s*(\d{1,2}))?\+?\s+year", re.IGNORECASE)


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
            if os.path.exists(normalized):
                command = [normalized, "--version"]
            else:
                command = [normalized, "--version"]
            output = subprocess.check_output(
                command,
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


def create_chrome_driver(chrome_options):
    version_main = detect_chrome_major_version()
    if version_main:
        try:
            return uc.Chrome(options=chrome_options, version_main=version_main)
        except Exception as error:
            print(
                f"[scraper] version_main={version_main} launch failed, retrying default: {error}",
                file=sys.stderr,
            )
    return uc.Chrome(options=chrome_options)


def apply_profile_args(chrome_options):
    user_data_dir = os.environ.get("LINKEDIN_CHROME_USER_DATA_DIR")
    profile_dir = os.environ.get("LINKEDIN_CHROME_PROFILE_DIR")
    if user_data_dir:
        try:
            os.makedirs(user_data_dir, exist_ok=True)
        except Exception:
            pass
        chrome_options.add_argument(f"--user-data-dir={user_data_dir}")
    if profile_dir:
        chrome_options.add_argument(f"--profile-directory={profile_dir}")


def as_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on"}
    return default


def as_int(value, default, minimum=1, maximum=200):
    try:
        parsed = int(value)
    except Exception:
        parsed = default
    return max(minimum, min(parsed, maximum))


def sleep_jitter(min_seconds=0.6, max_seconds=1.1):
    time.sleep(random.uniform(min_seconds, max_seconds))


def get_page_text(driver):
    try:
        return driver.find_element(By.TAG_NAME, "body").text.lower()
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
            body = get_page_text(driver)
            if not VERIFICATION_RE.search(body):
                return True
        time.sleep(2)
    return False


def normalize_job_url(url):
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    if not parsed.scheme:
        return ""
    path = (parsed.path or "").rstrip("/")
    job_id_match = JOB_ID_RE.search(path)
    if job_id_match:
        path = f"/jobs/view/{job_id_match.group(1)}"
    cleaned = parsed._replace(query="", fragment="", path=path)
    return urlunparse(cleaned)


def extract_job_id(url):
    match = JOB_ID_RE.search(url or "")
    return match.group(1) if match else None


def find_first(scope, selectors):
    for selector in selectors:
        try:
            return scope.find_element(By.CSS_SELECTOR, selector)
        except Exception:
            continue
    return None


def text_from_first(scope, selectors):
    element = find_first(scope, selectors)
    if element is None:
        return ""
    try:
        return element.text.strip()
    except Exception:
        return ""


def find_cards(driver):
    for selector in CARD_SELECTORS:
        cards = driver.find_elements(By.CSS_SELECTOR, selector)
        if cards:
            return cards
    return []


def has_easy_apply(card):
    try:
        card_text = card.text.lower()
    except Exception:
        card_text = ""
    return "easy apply" in card_text


def is_already_applied(card):
    try:
        return bool(re.search(r"\bapplied\b", card.text.lower()))
    except Exception:
        return False


def build_search_url(keyword, location, easy_apply_only=True, sort_by="R", start=0, date_posted=None):
    params = {
        "keywords": keyword,
        "location": location,
        "sortBy": sort_by or "R",
        "start": start,
    }
    if easy_apply_only:
        params["f_AL"] = "true"

    if date_posted:
        posted_map = {
            "24h": "r86400",
            "day": "r86400",
            "week": "r604800",
            "month": "r2592000",
        }
        normalized = str(date_posted).strip().lower()
        if normalized in posted_map:
            params["f_TPR"] = posted_map[normalized]
        elif normalized.startswith("r") and normalized[1:].isdigit():
            params["f_TPR"] = normalized

    return f"https://www.linkedin.com/jobs/search/?{urlencode(params)}"


def login(driver, email, password, headless):
    driver.get("https://www.linkedin.com/feed/")
    WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    if is_logged_in(driver):
        return

    driver.get("https://www.linkedin.com/login")
    WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.ID, "username")))

    username_field = driver.find_element(By.ID, "username")
    password_field = driver.find_element(By.ID, "password")
    username_field.send_keys(Keys.CONTROL + "a")
    username_field.send_keys(email)
    password_field.send_keys(Keys.CONTROL + "a")
    password_field.send_keys(password)
    driver.find_element(By.CSS_SELECTOR, "button[type='submit']").click()

    WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
    sleep_jitter(2.0, 3.0)

    current_url = (driver.current_url or "").lower()
    page_text = get_page_text(driver)
    if is_logged_in(driver):
        return

    if "checkpoint" in current_url or "challenge" in current_url or VERIFICATION_RE.search(page_text):
        if not headless:
            timeout_seconds = as_int(
                os.environ.get("LINKEDIN_MANUAL_LOGIN_TIMEOUT_SECONDS"),
                default=180,
                minimum=30,
                maximum=1800,
            )
            if wait_for_manual_verification(driver, timeout_seconds):
                return
        raise RuntimeError(
            "LinkedIn requested CAPTCHA/OTP verification after login. "
            "Complete verification in a regular Chrome session first."
        )
    if "/login" in current_url and "/jobs" not in current_url and "/feed" not in current_url:
        raise RuntimeError(
            "LinkedIn login failed. Check credentials or complete account verification."
        )


def wait_for_results_page(driver):
    WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.TAG_NAME, "body")))

    def has_cards(_driver):
        return len(find_cards(_driver)) > 0

    try:
        WebDriverWait(driver, 12).until(has_cards)
        return True
    except Exception:
        return False


def scroll_results_panel(driver, rounds=6):
    list_panel = None
    for selector in [".jobs-search-results-list", ".scaffold-layout__list", ".scaffold-layout__list-container"]:
        try:
            list_panel = driver.find_element(By.CSS_SELECTOR, selector)
            break
        except Exception:
            continue

    for _ in range(rounds):
        try:
            if list_panel is not None:
                driver.execute_script("arguments[0].scrollTop = arguments[0].scrollHeight;", list_panel)
            else:
                driver.execute_script("window.scrollBy(0, 1600);")
        except Exception:
            pass
        sleep_jitter(0.6, 1.1)


def click_card(driver, card):
    target = find_first(card, TITLE_SELECTORS) or card
    try:
        driver.execute_script("arguments[0].scrollIntoView({block:'center'});", target)
        driver.execute_script("arguments[0].click();", target)
        sleep_jitter(0.7, 1.2)
        return True
    except Exception:
        try:
            target.click()
            sleep_jitter(0.7, 1.2)
            return True
        except Exception:
            return False


def get_panel_details(driver):
    details = {"description": "", "posted": ""}
    for _ in range(3):
        for selector in DESCRIPTION_SELECTORS:
            try:
                text = driver.find_element(By.CSS_SELECTOR, selector).text.strip()
                if len(text) >= 40:
                    details["description"] = text[:4000]
                    break
            except Exception:
                continue
        if details["description"]:
            break
        sleep_jitter(0.5, 0.9)

    for selector in POSTED_SELECTORS:
        try:
            posted = driver.find_element(By.CSS_SELECTOR, selector).text.strip()
            if posted:
                details["posted"] = posted
                break
        except Exception:
            continue
    return details


def get_description_from_new_tab(driver, job_url):
    original = driver.current_window_handle
    try:
        driver.execute_script("window.open(arguments[0], '_blank');", job_url)
        driver.switch_to.window(driver.window_handles[-1])
        WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.TAG_NAME, "body")))
        sleep_jitter(1.0, 1.4)
        for selector in DESCRIPTION_SELECTORS:
            try:
                text = driver.find_element(By.CSS_SELECTOR, selector).text.strip()
                if text:
                    return text[:4000]
            except Exception:
                continue
    except Exception:
        return ""
    finally:
        try:
            if driver.current_window_handle != original:
                driver.close()
                driver.switch_to.window(original)
        except Exception:
            pass
    return ""


def summarize_requirements(description):
    if not description:
        return ""
    lines = []
    for raw_line in description.splitlines():
        line = raw_line.strip(" -•\t").strip()
        if not line:
            continue
        lowered = line.lower()
        if (
            "required" in lowered
            or "must" in lowered
            or "qualification" in lowered
            or "experience" in lowered
            or "skills" in lowered
        ):
            lines.append(line)
        if len(lines) >= 4:
            break

    years = []
    for match in EXPERIENCE_RE.finditer(description):
        start_year = int(match.group(1))
        end_year = int(match.group(2)) if match.group(2) else start_year
        years.append(max(start_year, end_year))
    if years:
        lines.insert(0, f"Estimated experience required: {max(years)} years")

    if not lines:
        return ""
    return " | ".join(lines)[:600]


def extract_card_basics(card, default_location):
    title_el = find_first(card, TITLE_SELECTORS)
    if title_el is None:
        return None

    title = ""
    url = ""
    try:
        title = title_el.get_attribute("aria-label") or title_el.text.strip()
    except Exception:
        title = ""
    try:
        url = normalize_job_url(title_el.get_attribute("href") or "")
    except Exception:
        url = ""

    if not title or not url:
        return None

    job_id = extract_job_id(url)
    if not job_id:
        try:
            dom_id = card.get_dom_attribute("data-occludable-job-id")
            if dom_id:
                job_id = str(dom_id).strip()
        except Exception:
            pass

    company = text_from_first(card, COMPANY_SELECTORS) or "Unknown"
    job_location = text_from_first(card, LOCATION_SELECTORS) or default_location
    snippet = text_from_first(card, SNIPPET_SELECTORS)

    return {
        "job_id": job_id or "",
        "job_title": title,
        "company": company,
        "location": job_location,
        "url": url,
        "snippet": snippet,
        "easy_apply": has_easy_apply(card),
        "already_applied": is_already_applied(card),
    }


def scrape_keyword(driver, keyword, location, max_jobs, options, seen_urls, seen_ids):
    jobs = []
    start = 0
    max_pages = as_int(options.get("max_pages_per_keyword"), default=8, minimum=1, maximum=30)
    no_progress_pages = 0

    for _ in range(max_pages):
        search_url = build_search_url(
            keyword=keyword,
            location=location,
            easy_apply_only=options["easy_apply_only"],
            sort_by=options["sort_by"],
            start=start,
            date_posted=options.get("date_posted"),
        )
        driver.get(search_url)
        if not wait_for_results_page(driver):
            break

        if VERIFICATION_RE.search(get_page_text(driver)):
            raise RuntimeError(
                "LinkedIn verification gate detected while scraping search results."
            )

        scroll_results_panel(driver, rounds=6)
        cards = find_cards(driver)
        if not cards:
            break

        page_new = 0
        for card in cards:
            if len(jobs) >= max_jobs:
                break
            try:
                basics = extract_card_basics(card, location)
            except Exception:
                continue
            if not basics:
                continue

            if basics["already_applied"]:
                continue
            if options["easy_apply_only"] and not basics["easy_apply"]:
                continue

            url = basics["url"]
            job_id = basics["job_id"]
            if url in seen_urls or (job_id and job_id in seen_ids):
                continue

            description = basics["snippet"] or ""
            posted = ""
            if options["fetch_descriptions"] or not description:
                if click_card(driver, card):
                    panel = get_panel_details(driver)
                    description = panel["description"] or description
                    posted = panel["posted"]

                if options["fetch_descriptions"] and len(description) < 80:
                    description = get_description_from_new_tab(driver, url) or description

            requirements = summarize_requirements(description)
            if not requirements and posted:
                requirements = f"Posted: {posted}"[:600]

            jobs.append(
                {
                    "jobTitle": basics["job_title"],
                    "company": basics["company"],
                    "description": description[:4000],
                    "requirements": requirements,
                    "url": url,
                    "platform": "linkedin",
                    "location": basics["location"],
                }
            )
            seen_urls.add(url)
            if job_id:
                seen_ids.add(job_id)
            page_new += 1

        if len(jobs) >= max_jobs:
            break

        if page_new == 0:
            no_progress_pages += 1
            if no_progress_pages >= 2:
                break
        else:
            no_progress_pages = 0

        start += 25
        sleep_jitter(0.8, 1.4)

    return jobs


def parse_job_titles(raw_titles):
    if isinstance(raw_titles, str):
        return [raw_titles.strip()] if raw_titles.strip() else []
    if isinstance(raw_titles, list):
        cleaned = []
        for value in raw_titles:
            text = str(value).strip()
            if text:
                cleaned.append(text)
        return cleaned
    return []


def main():
    raw = sys.stdin.read()
    if not raw.strip():
        emit({"error": "No input provided."})
        return

    try:
        payload = json.loads(raw)
    except Exception as error:
        emit({"error": f"Invalid input JSON: {error}"})
        return

    email = str(payload.get("email") or "").strip()
    password = str(payload.get("password") or "").strip()
    job_titles = parse_job_titles(payload.get("jobTitles")) or ["software engineer"]
    location = str(payload.get("location") or "United States").strip()
    max_jobs = as_int(payload.get("maxJobs"), default=25, minimum=1, maximum=200)
    headless = as_bool(payload.get("headless"), default=True)
    fetch_descriptions = as_bool(payload.get("fetchDescriptions"), default=False)

    options = {
        "fetch_descriptions": fetch_descriptions,
        "easy_apply_only": as_bool(payload.get("easyApplyOnly"), default=True),
        "sort_by": str(payload.get("sortBy") or "R").strip(),
        "date_posted": payload.get("datePosted"),
        "max_pages_per_keyword": payload.get("maxPagesPerKeyword"),
    }

    if not email or not password:
        emit({"error": "Missing email or password."})
        return
    if not job_titles:
        emit({"error": "No job titles provided."})
        return

    chrome_options = uc.ChromeOptions()
    if headless:
        chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--disable-notifications")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--lang=en-US,en")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    apply_profile_args(chrome_options)

    driver = None
    try:
        driver = create_chrome_driver(chrome_options)
        login(driver, email, password, headless)

        seen_urls = set()
        seen_ids = set()
        all_jobs = []
        for index, keyword in enumerate(job_titles):
            remaining_slots = max_jobs - len(all_jobs)
            if remaining_slots <= 0:
                break

            remaining_keywords = max(1, len(job_titles) - index)
            per_keyword_limit = max(1, math.ceil(remaining_slots / remaining_keywords))
            try:
                jobs = scrape_keyword(
                    driver=driver,
                    keyword=keyword,
                    location=location,
                    max_jobs=per_keyword_limit,
                    options=options,
                    seen_urls=seen_urls,
                    seen_ids=seen_ids,
                )
                all_jobs.extend(jobs)
            except Exception as error:
                print(f"[scraper] Keyword '{keyword}' failed: {error}", file=sys.stderr)

        emit({"jobs": all_jobs[:max_jobs]})

    except Exception as error:
        emit({"error": str(error), "traceback": traceback.format_exc()})
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass


if __name__ == "__main__":
    main()
