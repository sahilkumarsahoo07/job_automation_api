# ======================================================================
# File: api/routes.py
# Description: Core API logic with advanced scraping and matching.
# ======================================================================

from fastapi import APIRouter, UploadFile, File, HTTPException, Query, Depends, status
from typing import List, Tuple, Optional, Any
from pydantic import EmailStr
from pymongo import MongoClient
from bson import ObjectId, Binary
from bson.errors import InvalidId
import re
import fitz  # PyMuPDF
import spacy
from io import BytesIO
from datetime import datetime
from enum import Enum
import time
import random

# --- Selenium and Undetected Chromedriver Imports ---
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException, SessionNotCreatedException

# --- Advanced Matching and NLP Imports ---
from spacy.matcher import PhraseMatcher
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# --- Import from other local api files ---
from .auth import get_current_user, UserInDB, UserRole
from .models import PyObjectId, ResumeModel, JobModel, JobInDBModel, RankedJobModel

# --- Router Initialization ---
router = APIRouter()

# --- Database & NLP Model Setup ---
MONGO_URI = "mongodb+srv://ssahoo:oZaJBts4kZBrWW4U@cluster0.7myzfeh.mongodb.net/?retryWrites=true&w=majority&appName=Cluster0"
client = MongoClient(MONGO_URI)
db = client["job_automation"]
resume_collection = db["resumes"]
job_collection = db["jobs"]
scrape_logs_collection = db["scrape_logs"]
nlp = spacy.load("en_core_web_sm")

# --- Enums ---
class JobPortal(str, Enum):
    all = "all"
    indeed = "indeed"
    linkedin = "linkedin"
    naukri = "naukri"

# --- PDF and Text Extraction Helpers ---
def extract_text_from_pdf(pdf_stream: BytesIO) -> str:
    doc = fitz.open(stream=pdf_stream, filetype="pdf")
    return "".join(page.get_text() for page in doc)

def extract_name(text: str) -> str:
    doc = nlp(text)
    for ent in doc.ents:
        if ent.label_ == 'PERSON' and len(ent.text.split()) > 1:
            return ent.text.strip()
    return "Name Not Found"

def extract_email(text: str) -> str:
    email = re.search(r'[\w\.-]+@[\w\.-]+', text)
    return email.group(0) if email else "Email Not Found"

def extract_phone(text: str) -> str:
    phone = re.search(r'\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}', text)
    return phone.group(0) if phone else "Phone Not Found"

def extract_skills(text: str) -> List[str]:
    SKILL_PATTERNS = [
        'python', 'java', 'c++', 'javascript', 'typescript', 'go', 'ruby', 'react', 'angular', 'vue.js',
        'django', 'flask', 'fastapi', 'spring boot', 'sql', 'nosql', 'mongodb', 'postgresql', 'mysql',
        'aws', 'azure', 'gcp', 'google cloud', 'docker', 'kubernetes', 'terraform', 'git', 'ci/cd',
        'machine learning', 'deep learning', 'data science', 'natural language processing', 'nlp',
        'scikit-learn', 'pandas', 'numpy', 'tensorflow', 'pytorch', 'api design', 'restful apis',
        'rag', 'llm', 'vector database', 'langchain', 'ollama'
    ]
    doc = nlp(text.lower())
    matcher = PhraseMatcher(nlp.vocab, attr='LOWER')
    skill_patterns = [nlp.make_doc(skill) for skill in SKILL_PATTERNS]
    matcher.add("SKILLS", skill_patterns)
    matches = matcher(doc)
    found_skills = {doc[start:end].text for match_id, start, end in matches}
    return sorted(list(found_skills))

# ======================================================================
# --- Scraper Logic ---
# ======================================================================

def parse_linkedin_time(time_str: str) -> int:
    # (This function is specific to LinkedIn and remains unchanged)
    if not time_str: return 99
    time_str = time_str.lower()
    try:
        num_match = re.search(r'\d+', time_str)
        if not num_match: return 0
        num = int(num_match.group(0))
        if any(unit in time_str for unit in ["hour", "hr", "minute", "min", "second", "sec"]): return 0
        if "day" in time_str: return num
        if "week" in time_str: return num * 7
        if "month" in time_str: return num * 30
        if "year" in time_str: return num * 365
    except (IndexError, ValueError): return 0
    return 99

def handle_popup_and_click(driver, element_to_click):
    try:
        close_button = driver.find_element(By.CSS_SELECTOR, 'button[aria-label="close"]')
        close_button.click()
        print("   - Closed a pop-up modal.")
        time.sleep(1)
    except NoSuchElementException:
        pass
    try:
        driver.execute_script("arguments[0].click();", element_to_click)
    except Exception as e:
        print(f"   - Could not click element even with JS. Error: {e}")

# --- UPDATED: Indeed scraper now extracts all structured details ---
def scrape_indeed(driver: uc.Chrome, keywords: List[str], location: str, max_pages: int) -> List[dict]:
    
    def extract_detail(driver, label):
        """Helper to find a detail in the 'Job details' section."""
        try:
            # This XPath finds a heading (like 'Pay' or 'Job type') and then gets the text from the list item that follows.
            xpath = f"//h3[text()='{label}']/following-sibling::div//li"
            return driver.find_element(By.XPATH, xpath).text
        except NoSuchElementException:
            return None

    all_jobs = []
    query = "+".join(keywords)
    for page in range(max_pages):
        url = f"https://in.indeed.com/jobs?q={query}&l={location}&start={page * 10}"
        print(f"Scraping Indeed page {page + 1}: {url}")
        driver.get(url)
        try:
            WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.ID, "mosaic-provider-jobcards")))
            job_cards = driver.find_elements(By.XPATH, '//*[@id="mosaic-provider-jobcards"]/ul/li')
            if not job_cards: break
            for card in job_cards:
                try:
                    job_link_element = card.find_element(By.CSS_SELECTOR, 'h2.jobTitle > a')
                    handle_popup_and_click(driver, job_link_element)
                    time.sleep(2)
                    
                    # Wait for the main description pane to be visible
                    pane = WebDriverWait(driver, 10).until(
                        EC.presence_of_element_located((By.ID, "jobsearch-ViewjobPaneWrapper"))
                    )

                    # --- Extract all data from the details pane ---
                    description = pane.find_element(By.ID, "jobDescriptionText").text
                    title = pane.find_element(By.CSS_SELECTOR, 'h2[data-testid="jobsearch-JobInfoHeader-title"]').text.replace('\n', ' ').strip()
                    company = pane.find_element(By.CSS_SELECTOR, 'div[data-testid="inlineHeader-companyName"]').text
                    loc = pane.find_element(By.CSS_SELECTOR, 'div[data-testid="inlineHeader-companyLocation"]').text
                    link = job_link_element.get_attribute('href') # Get link from original card

                    # Use the helper to get structured details
                    pay = extract_detail(pane, "Pay")
                    job_type = extract_detail(pane, "Job type")
                    schedule = extract_detail(pane, "Shift and schedule")

                    all_jobs.append({
                        "title": title, "company": company, "location": loc, "link": link,
                        "source": "Indeed", "description": description, "pay": pay,
                        "job_type": job_type, "schedule": schedule
                    })
                except (NoSuchElementException, TimeoutException) as e:
                    print(f"   - Skipping a job card due to an error: {type(e).__name__}")
                    continue
        except TimeoutException:
            print(f"   - Timeout on page {page + 1}. A CAPTCHA might be blocking.")
            break
        time.sleep(random.randint(3, 7))
    return all_jobs

# NOTE: The functions below still need to be updated to scrape full descriptions
def scrape_naukri(driver: uc.Chrome, keywords: List[str], location: str, max_pages: int) -> List[dict]:
    all_jobs = []
    query = "-".join(keywords).lower()
    location_query = location.lower()
    
    for page in range(max_pages):
        base_url = f"https://www.naukri.com/{query}-jobs-in-{location_query}"
        current_url = f"{base_url}-{page + 1}" if page > 0 else base_url
        print(f"Scraping Naukri page {page + 1}: {current_url}")
        driver.get(current_url)
        time.sleep(5)
        
        try:
            WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.CSS_SELECTOR, "div.srp-jobtuple-wrapper")))
            # Get all the links first from the search page
            job_links = [
                wrapper.find_element(By.CSS_SELECTOR, 'a.title').get_attribute('href')
                for wrapper in driver.find_elements(By.CSS_SELECTOR, "div.srp-jobtuple-wrapper")
            ]
            
            # Now, loop through each link to get the full details
            for link in job_links:
                try:
                    print(f"   - Visiting detail page: {link}")
                    driver.get(link)
                    time.sleep(3) # Wait for the detail page to load

                    # --- YOU NEED TO FIND THESE SELECTORS USING "INSPECT ELEMENT" ---
                    title = driver.find_element(By.CSS_SELECTOR, ".jd-header-title").text # <<<<< FIND THIS SELECTOR
                    company = driver.find_element(By.CSS_SELECTOR, ".jd-header-comp-name a").text # <<<<< FIND THIS SELECTOR
                    
                    # For the full description, Naukri often uses a class like 'job-description'
                    description = driver.find_element(By.CSS_SELECTOR, ".dang-inner-html").text # <<<<< FIND THIS SELECTOR
                    
                    # Naukri often puts details in a 'details' section
                    pay = driver.find_element(By.CSS_SELECTOR, ".salary .details").text # <<<<< FIND THIS SELECTOR
                    job_type_element = driver.find_element(By.CSS_SELECTOR, ".get-set-role .details") # <<<<< FIND THIS SELECTOR
                    job_type = job_type_element.text if job_type_element else None
                    
                    # The location might be in the header of the details page
                    location = driver.find_element(By.CSS_SELECTOR, ".location .loc-info").text # <<<<< FIND THIS SELECTOR

                    all_jobs.append({
                        "title": title, "company": company, "location": location, "link": link,
                        "source": "Naukri.com", "description": description, "pay": pay,
                        "job_type": job_type, "schedule": None # Naukri may not always list schedule
                    })
                except Exception as e:
                    print(f"   - Could not parse detail page {link}. Error: {e}")
                    continue

        except TimeoutException:
            print(f"   - Timeout on page {page + 1}. Stopping Naukri scrape.")
            break
        
    return all_jobs

def scrape_linkedin(driver: uc.Chrome, keywords: List[str], location: str, max_days_old: int) -> List[dict]:
    all_jobs = []
    query = "%20".join(keywords)
    url = f"https://www.linkedin.com/jobs/search?keywords={query}&location={location}&f_TPR=r604800&position=1&pageNum=0"
    
    print(f"Scraping LinkedIn: {url}")
    driver.get(url)
    time.sleep(5)
    
    try:
        # Scroll down to load jobs
        last_height = driver.execute_script("return document.body.scrollHeight")
        for _ in range(3):
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            time.sleep(5)
            new_height = driver.execute_script("return document.body.scrollHeight")
            if new_height == last_height:
                break
            last_height = new_height

        job_cards = driver.find_elements(By.CSS_SELECTOR, 'div.job-search-card')
        print(f"   - Found {len(job_cards)} job cards on LinkedIn.")

        for card in job_cards:
            try:
                driver.execute_script("arguments[0].click();", card)
                time.sleep(2)

                details_pane = WebDriverWait(driver, 10).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, "section.two-pane-serp-page__detail-view"))
                )

                title = details_pane.find_element(By.CSS_SELECTOR, 'h2.top-card-layout__title').text
                subline = details_pane.find_element(By.CSS_SELECTOR, 'h4.top-card-layout__second-subline').text.split('\n')
                company = subline[0].strip()
                location = subline[1].strip() if len(subline) > 1 else "Location not found"
                link = card.find_element(By.TAG_NAME, 'a').get_attribute('href')
                
                # --- THIS IS THE CORRECTED LINE ---
                # We target the specific div that holds the text, not its parent container.
                description_container = details_pane.find_element(By.CSS_SELECTOR, 'div.show-more-less-html__markup')
                description = description_container.text
                
                pay = None
                job_type = None
                schedule = None

                try:
                    criteria_items = details_pane.find_elements(By.CSS_SELECTOR, 'li.description__job-criteria-item')
                    for item in criteria_items:
                        header = item.find_element(By.TAG_NAME, 'h3').text.lower()
                        value = item.find_element(By.TAG_NAME, 'span').text
                        if "employment type" in header:
                            job_type = value
                except NoSuchElementException:
                    pass

                all_jobs.append({
                    "title": title, "company": company, "location": location, "link": link,
                    "source": "LinkedIn", "description": description, "pay": pay,
                    "job_type": job_type, "schedule": schedule
                })
                
            except (NoSuchElementException, TimeoutException) as e:
                print(f"   - Skipping a LinkedIn card. Error: {type(e).__name__} - {e}")
                continue
                
    except TimeoutException:
        print("   - Timed out waiting for LinkedIn job cards to load.")
        
    return all_jobs

def run_all_scrapers(portals: List[JobPortal], keywords: List[str], location: str, pages: int, linkedin_max_days: int) -> Tuple[List[dict], List[str]]:
    all_jobs, scraped_portals = [], []
    options = uc.ChromeOptions()
    options.add_argument("--window-size=1200,800")
    options.add_argument('--disable-blink-features=AutomationControlled')
    print(">>> A Chrome window will open. If a CAPTCHA appears, please solve it manually. <<<")
    try:
        with uc.Chrome(options=options, use_subprocess=True) as driver:
            if JobPortal.indeed in portals:
                all_jobs.extend(scrape_indeed(driver, keywords, location, pages)); scraped_portals.append("Indeed")
            if JobPortal.naukri in portals:
                all_jobs.extend(scrape_naukri(driver, keywords, location, pages)); scraped_portals.append("Naukri.com")
            if JobPortal.linkedin in portals:
                all_jobs.extend(scrape_linkedin(driver, keywords, location, linkedin_max_days)); scraped_portals.append("LinkedIn")
    except SessionNotCreatedException as e:
        raise HTTPException(status_code=500, detail="Failed to start the web scraper due to a browser/driver version mismatch.")
    print("\nAll scraping tasks finished.")
    return all_jobs, scraped_portals

def remove_duplicates(jobs: List[dict]) -> List[dict]:
    seen, unique_jobs = set(), []
    for job in jobs:
        key = (job["title"].lower().strip(), job["company"].lower().strip())
        if key not in seen:
            seen.add(key); unique_jobs.append(job)
    return unique_jobs

def rank_jobs(resume: dict, jobs: List[dict]) -> List[dict]:
    resume_skills = set(s.lower() for s in resume.get("skills", []))
    if not resume_skills: return []
    resume_doc = " ".join(resume_skills)
    ranked_jobs = []
    job_docs = [job["description"] for job in jobs if job.get("description")]
    valid_jobs = [job for job in jobs if job.get("description")]
    if not valid_jobs: return []
    vectorizer = TfidfVectorizer(stop_words='english', ngram_range=(1, 2))
    full_corpus = [resume_doc] + job_docs
    tfidf_matrix = vectorizer.fit_transform(full_corpus)
    cosine_scores = cosine_similarity(tfidf_matrix[0:1], tfidf_matrix[1:])
    for i, job in enumerate(valid_jobs):
        job_skills = set(extract_skills(job["description"]))
        matched_skills = list(resume_skills.intersection(job_skills))
        job["score"] = round(float(cosine_scores[0][i]), 3)
        job["matched_skills"] = matched_skills
        job.pop("_id", None)
        ranked_jobs.append(job)
    return sorted(ranked_jobs, key=lambda x: x["score"], reverse=True)

# ======================================================================
# --- API Endpoints ---
# ======================================================================
@router.post("/resume/parse", response_model=ResumeModel, status_code=201, tags=["Resume Management"])
async def parse_and_store_resume(file: UploadFile = File(...), current_user: UserInDB = Depends(get_current_user)):
    if file.content_type != "application/pdf": raise HTTPException(400, "Invalid file type.")
    file_content = await file.read()
    text = extract_text_from_pdf(BytesIO(file_content))
    resume_email = extract_email(text)
    if resume_email == "Email Not Found": raise HTTPException(400, "Could not extract email.")
    parsed_data = {"name": extract_name(text), "email": resume_email, "phone": extract_phone(text), "skills": extract_skills(text), "uploaded_at": datetime.utcnow(), "uploaded_by_email": current_user.email, "file_content": Binary(file_content)}
    result = resume_collection.insert_one(parsed_data)
    created_resume = resume_collection.find_one({"_id": result.inserted_id})
    return created_resume

@router.get("/resumes", response_model=List[ResumeModel], tags=["Resume Management"])
def get_resumes_by_role(current_user: UserInDB = Depends(get_current_user)):
    query = {} if current_user.role in [UserRole.admin, UserRole.manager] else {"uploaded_by_email": current_user.email}
    return list(resume_collection.find(query, {"file_content": 0}).sort("uploaded_at", -1))

@router.delete("/resume/{resume_id}", status_code=200, tags=["Resume Management"])
def delete_resume(resume_id: str, current_user: UserInDB = Depends(get_current_user)):
    try: obj_id = ObjectId(resume_id)
    except InvalidId: raise HTTPException(400, "Invalid resume ID format.")
    resume = resume_collection.find_one({"_id": obj_id})
    if not resume: raise HTTPException(404, "Resume not found.")
    if current_user.role not in [UserRole.admin, UserRole.manager] and resume.get("uploaded_by_email") != current_user.email:
        raise HTTPException(403, "Permission denied.")
    resume_collection.delete_one({"_id": obj_id})
    return {"message": "Resume successfully deleted."}

@router.get("/jobs/scrape", tags=["Job Scraping & Matching"])
def scrape_and_store_jobs(
    keywords: str = Query(..., description="Comma-separated keywords"),
    location: str = Query(..., description="Job location"),
    pages: int = Query(2, ge=1, le=5, description="Pages to scrape per portal."),
    portals: JobPortal = Query(JobPortal.all, description="Portal to scrape."),
    linkedin_max_days: int = Query(3, ge=1, le=30, description="[LinkedIn only] Max age of posts."),
    current_user: UserInDB = Depends(get_current_user)
):
    keyword_list = [k.strip() for k in keywords.split(",")]
    selected_portals = [p for p in JobPortal if p.value != 'all'] if portals == JobPortal.all else [portals]
    raw_jobs, scraped = run_all_scrapers(selected_portals, keyword_list, location, pages, linkedin_max_days)
    unique_jobs = remove_duplicates(raw_jobs)
    upsert_count = 0
    if unique_jobs:
        for job in unique_jobs:
            if job.get("link"):
                result = job_collection.update_one(
                    {"link": job["link"]},
                    {"$set": job, "$setOnInsert": {"scraped_at": datetime.utcnow(), "scraped_by_user_id": current_user.id}},
                    upsert=True
                )
                if result.upserted_id: upsert_count += 1
    if upsert_count > 0:
        scrape_logs_collection.insert_one({
            "user_id": current_user.id, "user_email": current_user.email, "timestamp": datetime.utcnow(),
            "new_jobs_added": upsert_count, "portals_scraped": [p.value for p in selected_portals],
            "keywords": keyword_list, "location": location
        })
    return {
        "status": "Scraping complete", "jobs_found": len(raw_jobs), "unique_jobs_found": len(unique_jobs),
        "new_jobs_added_to_db": upsert_count, "portals_scraped": scraped,
        "scraped_by": {"user_id": str(current_user.id), "email": current_user.email}
    }

@router.get("/jobs", response_model=List[JobInDBModel], tags=["Job Scraping & Matching"])
def get_scraped_jobs(current_user: UserInDB = Depends(get_current_user)):
    query = {}
    if current_user.role not in [UserRole.admin, UserRole.manager]:
        query["scraped_by_user_id"] = current_user.id
    return list(job_collection.find(query).sort("scraped_at", -1))

@router.get("/jobs/match", response_model=List[RankedJobModel], tags=["Job Scraping & Matching"])
def match_and_rank_jobs(
    resume_id: Optional[str] = Query(None, description="Resume ID for matching."),
    email: Optional[EmailStr] = Query(None, description="Resume email for matching."),
    current_user: UserInDB = Depends(get_current_user)
):
    if not resume_id and not email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Provide 'resume_id' or 'email'.")
    resume = None
    if resume_id:
        try: obj_id = ObjectId(resume_id)
        except InvalidId: raise HTTPException(400, "Invalid resume ID format.")
        resume = resume_collection.find_one({"_id": obj_id})
    elif email:
        resume = resume_collection.find_one({"email": email}, sort=[("uploaded_at", -1)])
    if not resume:
        identifier = f"ID '{resume_id}'" if resume_id else f"email '{email}'"
        raise HTTPException(404, f"Resume with {identifier} not found.")
    if current_user.role not in [UserRole.admin, UserRole.manager] and resume.get("uploaded_by_email") != current_user.email:
        raise HTTPException(403, "Permission denied to access this resume.")
    job_query = {}
    if current_user.role not in [UserRole.admin, UserRole.manager]:
        job_query["scraped_by_user_id"] = current_user.id
    all_jobs_for_user = list(job_collection.find(job_query))
    return rank_jobs(resume, all_jobs_for_user)