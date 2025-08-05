# ======================================================================
# File: api/routes.py
# Description: All API logic in a single FastAPI file
# ======================================================================

from fastapi import APIRouter, UploadFile, File, HTTPException, Query
from typing import List, Tuple, Optional
from pydantic import BaseModel
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError
import re
import fitz  # PyMuPDF
import spacy
from io import BytesIO
import time
import random
from enum import Enum
import math

# Use undetected_chromedriver for better stealth and CAPTCHA avoidance
import undetected_chromedriver as uc
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException

# --------------------------- Router ----------------------------------
router = APIRouter()

# --------------------------- MongoDB Setup ---------------------------
# IMPORTANT: Replace with your actual MongoDB connection string
MONGO_URI = "mongodb+srv://ssahoo:oZaJBts4kZBrWW4U@cluster0.7myzfeh.mongodb.net/?retryWrites=true&w=majority&appName=Cluster0"
try:
    client = MongoClient(MONGO_URI)
    client.admin.command('ping') # Check connection
    db = client["job_automation"]
    resume_collection = db["resumes"]
    job_collection = db["jobs"]
    # Create unique indexes to prevent duplicate entries
    resume_collection.create_index("email", unique=True)
    job_collection.create_index("link", unique=True)
    print("✅ MongoDB connection successful.")
except Exception as e:
    print(f"❌ MongoDB connection failed: {e}")
    # Handle the error gracefully, maybe by disabling DB-dependent endpoints
    exit()


# --------------------------- NLP Model -------------------------------
# Load the SpaCy model for Named Entity Recognition
try:
    nlp = spacy.load("en_core_web_sm")
except OSError:
    print("❌ Spacy 'en_core_web_sm' model not found. Please run 'python -m spacy download en_core_web_sm'")
    exit()

# --------------------------- Pydantic Models --------------------------
class ResumeModel(BaseModel):
    name: str
    email: str
    phone: str
    skills: List[str]

class JobModel(BaseModel):
    title: str
    company: str
    location: str
    link: str
    source: str

class RankedJobModel(JobModel):
    score: float
    matched_skills: List[str]

# Enum for creating a dropdown in the API documentation (e.g., Swagger UI)
class JobPortal(str, Enum):
    all = "all"
    indeed = "indeed"
    linkedin = "linkedin"
    naukri = "naukri"


# --------------------------- Resume Helpers --------------------------
def extract_text_from_pdf(pdf_stream: BytesIO) -> str:
    """Extracts all text from a PDF file stream."""
    doc = fitz.open(stream=pdf_stream, filetype="pdf")
    return "".join(page.get_text() for page in doc)

def extract_name(text: str) -> str:
    doc = nlp(text)
    for ent in doc.ents:
        if ent.label_ == 'PERSON' and len(ent.text.split()) > 1:
            return ent.text.strip()

    # Fallback: Try extracting the first capitalized full name-looking line
    lines = text.splitlines()
    for line in lines:
        words = line.strip().split()
        if 2 <= len(words) <= 4 and all(w.istitle() for w in words):
            return line.strip()
    return "Name Not Found"

def extract_email(text: str) -> str:
    """Extracts an email address from text using regex."""
    email = re.search(r'[\w\.-]+@[\w\.-]+', text)
    return email.group(0) if email else "Email Not Found"

def extract_phone(text: str) -> str:
    """Extracts a phone number from text using regex."""
    phone = re.search(r'\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}', text)
    return phone.group(0) if phone else "Phone Not Found"

def extract_skills(text: str) -> List[str]:
    """Extracts a predefined list of skills from text."""
    known_skills = [
        'react', 'redux', 'javascript', 'html5', 'css3', 'tailwind css',
        'jquery', 'node.js', 'ajax', 'bootstrap', 'material ui', 'xml', 'dom',
        'responsive design', 'gsap', 'express.js', 'restful apis', 'sql', 'api integration',
        'git', 'vs code', 'visual studio', 'agile', 'scrum', 'seo optimization', 'wcag compliance',
        'python', 'java', 'c++', 'typescript', 'mongodb', 'mysql', 'postgresql',
        'docker', 'kubernetes', 'terraform', 'aws', 'azure', 'gcp'
    ]
    found_skills = {skill for skill in known_skills if re.search(r'\b' + re.escape(skill) + r'\b', text.lower())}
    return sorted(list(found_skills))

# --------------------------- HELPER for LinkedIn Time Parsing ------------------
def parse_linkedin_time(time_str: str) -> int:
    """
    Converts LinkedIn's time string (e.g., '2 days ago', '1 hr ago') 
    into an integer of days.
    """
    if not time_str:
        return 99 # Assume old if no time is found
        
    time_str = time_str.lower()
    try:
        # Handles cases like "Just now" or "Promoted" which have no numbers
        num_match = re.search(r'\d+', time_str)
        if not num_match: 
            return 0 
        
        num = int(num_match.group(0))

        # --- UPDATED: Now handles abbreviations like 'hr' and 'min' ---
        # If the post is in hours, minutes, or seconds, it's less than a day old.
        if any(unit in time_str for unit in ["hour", "hr", "minute", "min", "second", "sec"]):
            return 0
        
        if "day" in time_str:
            return num
        if "week" in time_str:
            return num * 7
        if "month" in time_str:
            return num * 30
        if "year" in time_str:
            return num * 365
            
    except (IndexError, ValueError):
        # Gracefully handle any unexpected format by considering it recent
        return 0
        
    # Default for formats not understood (e.g., just a date "YYYY-MM-DD")
    return 99

# --------------------------- Scraper Helpers --------------------------
def scrape_indeed(driver: uc.Chrome, keywords: List[str], location: str, max_pages: int) -> List[dict]:
    """Scrapes job listings from Indeed."""
    all_jobs = []
    query = "+".join(keywords)
    for page in range(max_pages):
        url = f"https://in.indeed.com/jobs?q={query}&l={location}&start={page * 10}"
        print(f"Scraping Indeed page {page + 1}: {url}")
        driver.get(url)

        try:
            print("   - Waiting up to 20 seconds for job cards or manual CAPTCHA...")
            WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.ID, "mosaic-provider-jobcards")))
            
            job_cards = driver.find_elements(By.XPATH, '//*[@id="mosaic-provider-jobcards"]/ul/li')
            if not job_cards: break
            
            print(f"   - Found {len(job_cards)} list items.")
            for card in job_cards:
                try:
                    beacon = card.find_element(By.CLASS_NAME, 'job_seen_beacon')
                    title = beacon.find_element(By.CSS_SELECTOR, 'h2.jobTitle span').get_attribute('title')
                    company = beacon.find_element(By.CSS_SELECTOR, '[data-testid="company-name"]').text
                    loc = beacon.find_element(By.CSS_SELECTOR, '[data-testid="text-location"]').text
                    link = beacon.find_element(By.CSS_SELECTOR, 'h2.jobTitle > a').get_attribute('href')
                    all_jobs.append({"title": title, "company": company, "location": loc, "link": link, "source": "Indeed"})
                except NoSuchElementException:
                    continue
        except TimeoutException:
            print(f"   - Timeout on page {page + 1}. A CAPTCHA might be blocking the process or page is empty.")
            break
        time.sleep(random.randint(3, 7))
    return all_jobs

def scrape_naukri(driver: uc.Chrome, keywords: List[str], location: str, max_pages: int) -> List[dict]:
    """Scrapes job listings from Naukri.com."""
    all_jobs = []
    query = "-".join(keywords).lower()
    location_query = location.lower()
    base_url = f"https://www.naukri.com/{query}-jobs-in-{location_query}"
    
    for page in range(max_pages):
        current_url = f"{base_url}-{page + 1}" if page > 0 else base_url
        print(f"Scraping Naukri page {page + 1}: {current_url}")
        driver.get(current_url)
        time.sleep(5)
        
        try:
            WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.CSS_SELECTOR, "div.srp-jobtuple-wrapper")))
            job_wrappers = driver.find_elements(By.CSS_SELECTOR, "div.srp-jobtuple-wrapper")
            if not job_wrappers: break
            
            print(f"   - Found {len(job_wrappers)} job wrappers.")
            for wrapper in job_wrappers:
                try:
                    title = wrapper.find_element(By.CSS_SELECTOR, 'a.title').text
                    company = wrapper.find_element(By.CSS_SELECTOR, 'a.comp-name').text
                    loc = wrapper.find_element(By.CSS_SELECTOR, 'span.locWdth').text
                    link = wrapper.find_element(By.CSS_SELECTOR, 'a.title').get_attribute('href')
                    all_jobs.append({"title": title, "company": company, "location": loc, "link": link, "source": "Naukri.com"})
                except NoSuchElementException:
                    continue
        except TimeoutException:
            print(f"   - Timeout on page {page + 1}. Stopping Naukri scrape.")
            break
        time.sleep(random.randint(3, 5))
    return all_jobs

def scrape_linkedin(driver: uc.Chrome, keywords: List[str], location: str, max_days_old: int) -> List[dict]:
    """Scrapes job listings from LinkedIn, filtering by post date."""
    all_jobs = []
    query = "%20".join(keywords)
    url = f"https://www.linkedin.com/jobs/search?keywords={query}&location={location}&f_WT=2&position=1&pageNum=0&f_TPR=r604800"
    
    print(f"Scraping LinkedIn page 1: {url}")
    print(f"   - Filtering for jobs posted within the last {max_days_old} days.")
    driver.get(url)
    time.sleep(5)
    
    try:
        last_height = driver.execute_script("return document.body.scrollHeight")
        for _ in range(3):
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            time.sleep(5)
            new_height = driver.execute_script("return document.body.scrollHeight")
            if new_height == last_height: break
            last_height = new_height
            
        WebDriverWait(driver, 20).until(EC.presence_of_element_located((By.CSS_SELECTOR, 'ul.jobs-search__results-list')))
        job_cards = driver.find_elements(By.CSS_SELECTOR, 'div.job-search-card')
        if not job_cards:
            print("   - No job cards found.")
            return []
        
        print(f"   - Found {len(job_cards)} job cards. Verifying details...")
        for card in job_cards:
            try:
                # --- CRITICAL FIX: Use a flexible selector for the time element ---
                # This finds <time> tags with class that STARTS WITH "job-search-card__listdate"
                # It now correctly captures both "job-search-card__listdate" and "job-search-card__listdate--new"
                time_posted_text = card.find_element(By.CSS_SELECTOR, 'time[class^="job-search-card__listdate"]').text
                
                days_ago = parse_linkedin_time(time_posted_text)
                if days_ago > max_days_old:
                    continue 

                title = card.find_element(By.CSS_SELECTOR, 'h3.base-search-card__title').text
                company = card.find_element(By.CSS_SELECTOR, 'h4.base-search-card__subtitle').text
                loc = card.find_element(By.CSS_SELECTOR, 'span.job-search-card__location').text
                link = card.find_element(By.CSS_SELECTOR, 'a.base-card__full-link').get_attribute('href')
                
                all_jobs.append({"title": title, "company": company, "location": loc, "link": link, "source": "LinkedIn"})
            except NoSuchElementException as e:
                # Print which element is missing to help with future debugging
                print(f"     - Skipping a card, couldn't find an element. Error: {e}")
                continue
    except TimeoutException:
        print("   - Timed out waiting for LinkedIn job container. May require login or CAPTCHA.")
    
    print(f"   - Successfully extracted {len(all_jobs)} jobs matching the time filter.")
    return all_jobs


def run_all_scrapers(portals: List[JobPortal], keywords: List[str], location: str, pages: int, linkedin_max_days: int) -> Tuple[List[dict], List[str]]:
    """
    Manages the WebDriver and calls the appropriate scrapers.
    Returns the jobs found and a list of portals that were actually scraped.
    """
    all_jobs = []
    scraped_portals = []
    options = uc.ChromeOptions()
    options.add_argument("--window-size=1200,800")
    options.add_argument('user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/108.0.0.0 Safari/537.36')
    options.add_argument('--disable-blink-features=AutomationControlled')

    print(">>> IMPORTANT: A Chrome window will open. If a CAPTCHA appears, please solve it manually. <<<")
    
    with uc.Chrome(options=options, use_subprocess=True) as driver:
        time.sleep(3)
        if JobPortal.indeed in portals:
            print("\n--- Starting Indeed Scraper ---")
            all_jobs.extend(scrape_indeed(driver, keywords, location, pages))
            scraped_portals.append(JobPortal.indeed.value)
            print("--- Finished Indeed Scraper ---")

        if JobPortal.naukri in portals:
            print("\n--- Starting Naukri Scraper ---")
            all_jobs.extend(scrape_naukri(driver, keywords, location, pages))
            scraped_portals.append(JobPortal.naukri.value)
            print("--- Finished Naukri Scraper ---")
            
        if JobPortal.linkedin in portals:
            print("\n--- Starting LinkedIn Scraper ---")
            all_jobs.extend(scrape_linkedin(driver, keywords, location, linkedin_max_days))
            scraped_portals.append(JobPortal.linkedin.value)
            print("--- Finished LinkedIn Scraper ---")

    print("\nAll scraping tasks finished. Browser closed.")
    return all_jobs, scraped_portals

def remove_duplicates(jobs: List[dict]) -> List[dict]:
    """Removes duplicate jobs based on a composite key of title and company."""
    seen = set()
    unique_jobs = []
    for job in jobs:
        key = (job["title"].lower().strip(), job["company"].lower().strip())
        if key not in seen:
            seen.add(key)
            unique_jobs.append(job)
    return unique_jobs

def rank_jobs(resume: dict, jobs: List[dict]) -> List[dict]:
    """Scores and ranks jobs based on skill matches with a resume."""
    resume_skills = set(s.lower() for s in resume.get("skills", []))
    if not resume_skills: return jobs

    ranked_jobs = []
    for job in jobs:
        job_text = f"{job.get('title', '')} {job.get('description', '')}".lower()
        matched_skills = [s for s in resume_skills if s in job_text]
        
        skill_score = len(matched_skills) / len(resume_skills) if resume_skills else 0
        title_score = 1 if any(s in job.get("title", "").lower() for s in resume_skills) else 0
        
        score = round((skill_score * 0.7) + (title_score * 0.3), 3)
        
        job["score"] = score
        job["matched_skills"] = matched_skills
        job.pop("_id", None)
        ranked_jobs.append(job)
        
    return sorted(ranked_jobs, key=lambda x: x["score"], reverse=True)


# ------------------------- Resume Endpoints --------------------------
@router.post("/resume/parse", response_model=ResumeModel, status_code=201, tags=["Resume"])
async def parse_and_store_resume(file: UploadFile = File(...)):
    """
    Parses a PDF resume, extracts key information, and stores it in the database.
    A 409 Conflict error is returned if a resume with the same email already exists.
    """
    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Invalid file type. Please upload a PDF.")
    
    file_bytes = await file.read()
    text = extract_text_from_pdf(BytesIO(file_bytes))
    
    parsed_data = {
        "name": extract_name(text),
        "email": extract_email(text),
        "phone": extract_phone(text),
        "skills": extract_skills(text),
    }

    if parsed_data["email"] == "Email Not Found":
        raise HTTPException(status_code=400, detail="Could not extract email from resume.")

    try:
        resume_collection.insert_one(parsed_data)
        print(f"--> Resume parsed and stored for {parsed_data['email']}")
    except DuplicateKeyError:
        raise HTTPException(status_code=409, detail=f"Resume with email '{parsed_data['email']}' already exists.")
    
    return parsed_data

@router.get("/resumes", response_model=List[ResumeModel], tags=["Resume"])
def get_all_resumes():
    """Retrieves all parsed resumes from the database."""
    return list(resume_collection.find({}, {"_id": 0}))


# -------------------------- Job Endpoints ----------------------------
@router.get("/jobs/scrape", tags=["Jobs"])
def scrape_and_store_jobs(
    keywords: str = Query(..., description="Comma-separated job keywords (e.g., 'python developer,data scientist')"),
    location: str = Query(..., description="Job location to search (e.g., 'Bengaluru')"),
    pages: int = Query(2, ge=1, le=5, description="Number of pages to scrape per portal (1-5). LinkedIn is always 1."),
    portals: JobPortal = Query(JobPortal.all, description="Select a single job portal to scrape"),
    linkedin_max_days: int = Query(3, ge=1, le=30, description="[LinkedIn only] Max age of job posts in days.")
):
    """
    Scrapes job listings from selected portals based on keywords and location.
    This is a long-running task. A browser window will open for manual CAPTCHA solving.
    """
    
    if portals == JobPortal.all:
        selected_portals = [p for p in JobPortal if p.value != 'all']
    else:
        selected_portals = [portals]

    keyword_list = [k.strip() for k in keywords.split(",")]
    
    raw_jobs, successfully_scraped_portals = run_all_scrapers(selected_portals, keyword_list, location, pages, linkedin_max_days)
    unique_jobs = remove_duplicates(raw_jobs)
    
    upsert_count = 0
    if unique_jobs:
        for job in unique_jobs:
            if job.get("link"):
                result = job_collection.update_one({"link": job["link"]}, {"$set": job}, upsert=True)
                if result.upserted_id: 
                    upsert_count += 1
    
    return {
        "status": "Scraping complete",
        "jobs_found": len(raw_jobs),
        "unique_jobs_found": len(unique_jobs),
        "new_jobs_added_to_db": upsert_count,
        "portals_scraped": successfully_scraped_portals
    }

@router.get("/jobs", response_model=List[JobModel], tags=["Jobs"])
def get_all_jobs():
    """Retrieves all stored jobs from the database."""
    return list(job_collection.find({}, {"_id": 0}))

@router.get("/jobs/match", response_model=List[RankedJobModel], tags=["Jobs"])
def match_and_rank_jobs(
    resume_email: Optional[str] = Query(None, description="Email for a specific resume. If omitted, the latest resume is used.")
):
    """
    Matches jobs against a resume. Provide an email to use a specific resume,
    or omit it to use the most recently uploaded one.
    """
    resume = None
    if resume_email:
        # Find the specific resume by email
        resume = resume_collection.find_one({"email": resume_email})
        if not resume:
            raise HTTPException(
                status_code=404, 
                detail=f"Resume with email '{resume_email}' not found. Please upload it via /resume/parse."
            )
    else:
        # Find the most recently uploaded resume
        resume = resume_collection.find_one({}, sort=[("_id", -1)])
        if not resume:
            raise HTTPException(
                status_code=404, 
                detail="No resume found in the database. Please upload one via /resume/parse first."
            )
    
    # Fetch all jobs from the database
    all_jobs = list(job_collection.find({}))
    if not all_jobs:
        raise HTTPException(
            status_code=404, 
            detail="No jobs found in the database. Please scrape them via /jobs/scrape first."
        )
    
    print(f"--> Matching {len(all_jobs)} jobs against resume for: {resume.get('email')}")
    
    # Rank the jobs based on the skills from the selected resume
    return rank_jobs(resume, all_jobs)

# ------------------------- Health Check -----------------------------
@router.get("/health", tags=["Health"])
def health_check():
    """Provides a basic health check of the API and its database connection."""
    try:
        client.admin.command('ping')
        mongo_connected = True
    except Exception:
        mongo_connected = False
        
    return {
        "status": "ok",
        "database_connected": mongo_connected,
        "resume_count_in_db": resume_collection.count_documents({}),
        "job_count_in_db": job_collection.count_documents({})
    }