############################################################
# Script Name: scrape_pharma_catalog.py
#
# Objective:
# Read a multi-page HTML drug catalog (local files or HTTP),
# extract each drug card with BeautifulSoup, clean the values
# (price, cold-chain flag, missing manufacturer), save a CSV
# backup, and load stg_scraped_drug_catalog idempotently.
#
# Created by : Vijayalakshmi R
# Created Date: 20/12/26
#
# Modified by:
# Modified date:
#
# Comments:
#
############################################################
# Pseudocode:
# START
#
# Step 1:  Import the required Python libraries.
# Step 2:  Read the settings from config/settings.ini.
# Step 3:  Set up logging to the console and a log file.
# Step 4:  Create the PostgreSQL engine and connect to it.
# Step 5:  Run the SQL file to create the catalog table.
# Step 6:  Fetch each HTML page (local file or HTTP request).
# Step 7:  Parse every div.drug-card with BeautifulSoup.
# Step 8:  Clean and normalize the extracted values.
# Step 9:  Remove duplicates, save the CSV backup, then truncate
#          and load the table in one transaction.
# Step 10: Log the summary, then close the database connection.
#
# END
############################################################
"""Web Scraper: Pharma Drug Catalog."""

# ----------------------------------------------------------
# Step 1: Import the required Python libraries
# ----------------------------------------------------------
import configparser                          # reads settings.ini (DB details, paths, scraping options)
import logging                               # writes messages to console and log file (instead of print)
import re                                    # regular expressions, used to clean the price text
import sys                                   # used at the end to return an exit code (0 = success, 1 = failure)
from datetime import datetime                # current date/time for log messages and the log file name
from pathlib import Path                     # clean file paths that work on Windows, Mac and Linux

import pandas as pd                          # holds records as a table, removes duplicates, writes CSV, loads DB
import requests                              # sends HTTP requests (used when use_local_files = false)
from bs4 import BeautifulSoup                # reads and searches HTML pages
from sqlalchemy import create_engine, text   # create_engine = DB connection; text = raw SQL command
from sqlalchemy.engine import URL            # builds the DB address safely (handles special characters in passwords)

# This file is in src/, so .parent.parent goes up two levels to the project root
BASE_DIR = Path(__file__).resolve().parent.parent

# Full path of the settings file: <project root>/config/settings.ini
CONFIG_FILE = BASE_DIR / "config" / "settings.ini"

# A named logger; we use it to write log messages
logger = logging.getLogger("web_scraper")


# ==========================================================
# Step 2: Read the settings
# ==========================================================
def load_config():
    """Read config/settings.ini."""
    # interpolation=None means "%" characters in passwords are read as plain text
    config = configparser.ConfigParser(interpolation=None)

    # config.read() returns an empty list if the file was not found
    if not config.read(CONFIG_FILE, encoding="utf-8"):
        # Stop with a clear message showing the missing path
        raise FileNotFoundError(f"Config file not found: {CONFIG_FILE}")

    # Give the loaded settings back to the caller
    return config


# ==========================================================
# Step 3: Set up logging
# ==========================================================
def setup_logging(log_file):
    """Send log messages to the console and a timestamped log file."""
    # Create the logs folder if it doesn't exist (no error if it does)
    log_file.parent.mkdir(parents=True, exist_ok=True)

    # Timestamp like 20261220_125400 so each run gets its own log file
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    # File name = script name + timestamp + .log
    # Example: scrape_pharma_catalog_20261220_125400.log
    log_file = log_file.with_name(f"{Path(__file__).stem}_{stamp}.log")

    logging.basicConfig(
        level=logging.INFO,                                         # record INFO, WARNING and ERROR messages
        format="%(asctime)s | %(levelname)s | %(message)s",         # line layout: time | level | message
        datefmt="%d/%m/%Y %H:%M:%S",                                # time layout: day/month/year hour:min:sec
        handlers=[logging.FileHandler(log_file, encoding="utf-8"),  # send messages to the log file...
                  logging.StreamHandler()],                         # ...and to the console screen
    )

    # Return the final log file path so main() can mention it
    return log_file


def now():
    """Current date and time as text for the start and end log lines."""
    return datetime.now().strftime("%d/%m/%Y %H:%M:%S")


# ==========================================================
# Step 4: Create the PostgreSQL engine
# ==========================================================
def get_engine(config):
    """Create the SQLAlchemy engine for PostgreSQL."""
    db = config["database"]                  # pick the [database] section of settings.ini

    url = URL.create(
        "postgresql+psycopg2",               # database type + driver
        username=db["user"],                 # DB username
        password=db["password"],             # DB password
        host=db["host"],                     # server location (localhost = your own computer)
        port=db.getint("port"),              # port number; getint turns "5432" into 5432
        database=db["dbname"],               # database name
    )

    # The engine is the object that manages DB connections
    return create_engine(url)


# ==========================================================
# Step 5: Schema initialization
# ==========================================================
def init_schema(engine, sql_file):
    """Run the SQL file so the catalog table exists."""
    # begin() opens a transaction: all changes are saved together, or undone on error
    with engine.begin() as conn:
        # Read the whole SQL file as text and run it on the database
        conn.exec_driver_sql(sql_file.read_text(encoding="utf-8"))

    # %s is replaced by the file name
    logger.info("Successfully executed SQL script: %s", sql_file.name)


# ==========================================================
# Step 6: Multi-page HTML fetching
# ==========================================================
def fetch_pages(scraping):
    """Return {page file name: HTML text} for every page that could be read."""
    pages = {}                                                      # will collect the HTML of each page

    # Split "page_1.html,page_2.html" into a clean list of file names
    page_files = [name.strip() for name in scraping["page_files"].split(",") if name.strip()]

    # getboolean turns the text "true"/"false" into True/False
    use_local = scraping.getboolean("use_local_files")

    for filename in page_files:                                     # go through each page one by one
        if use_local:
            # ---- Offline mode: read the HTML file from disk with pathlib ----
            path = BASE_DIR / scraping["local_html_dir"] / filename
            try:
                pages[filename] = path.read_text(encoding="utf-8")  # read the whole file as UTF-8 text
                logger.info("Read local file: %s", filename)
            except OSError as err:                                  # file missing or unreadable
                logger.error("Could not read %s: %s", path, err)
        else:
            # ---- HTTP mode: download the page from the web server ----
            url = f"{scraping['base_url']}/{filename}"              # e.g. http://localhost:8000/.../page_1.html
            try:
                # timeout stops the program from waiting forever if the server does not answer
                response = requests.get(url, timeout=scraping.getfloat("request_timeout_sec"))
                response.raise_for_status()                         # raises an error for 404, 500, etc.
                pages[filename] = response.text                     # the downloaded HTML text
                logger.info("Fetched URL: %s", url)
            except requests.RequestException as err:                # timeout, connection error or bad status
                logger.error("Request failed for %s: %s", url, err)

    return pages


# ==========================================================
# Helper: safely read text from an optional tag
# ==========================================================
def get_text(card, tag_name, css_class, default=None):
    """Return the trimmed text of a tag, or `default` if the tag is missing."""
    tag = card.find(tag_name, class_=css_class)     # find() returns None if the tag does not exist
    # Only call get_text() when the tag exists; this avoids "NoneType has no attribute get_text"
    return tag.get_text(strip=True) if tag else default


# ==========================================================
# Steps 7 and 8: Parse the DOM, then clean and normalize
# ==========================================================
def parse_page(html, source_page):
    """Extract one clean record from every div.drug-card on a page."""
    soup = BeautifulSoup(html, "html.parser")       # build the HTML tree using Python's built-in parser
    records = []                                    # will collect one dictionary per drug card

    for card in soup.select("div.drug-card"):       # CSS selector: every <div class="drug-card">
        # data-sku is an attribute of the card tag; trim spaces and make it UPPERCASE
        sku_code = (card.get("data-sku") or "").strip().upper()

        drug_name = get_text(card, "h2", "drug-name")                      # h2.drug-name (strip removes spaces)
        therapeutic_area = get_text(card, "span", "therapeutic-area")      # span.therapeutic-area
        dosage_form = get_text(card, "span", "dosage-form")                # span.dosage-form
        raw_price = get_text(card, "span", "unit-price", "")               # e.g. "$1,200.00"
        storage = get_text(card, "span", "storage-tag", "")                # e.g. "Cold-Chain (2-8°C)"
        stock_status = get_text(card, "span", "stock-status", "")          # e.g. "In Stock"
        manufacturer = get_text(card, "span", "manufacturer", "UNKNOWN")   # missing tag -> "UNKNOWN"

        # Keep only digits and the decimal point: "$1,200.00" -> "1200.00"
        clean_price = re.sub(r"[^0-9.]", "", raw_price)

        # Convert the cleaned price text into a number with 2 decimals
        try:
            unit_price = round(float(clean_price), 2)
        except ValueError:                           # empty or invalid price text
            unit_price = None

        # Skip cards missing a field the database requires (these columns are NOT NULL)
        if not sku_code or not drug_name or not therapeutic_area or not dosage_form or unit_price is None:
            logger.warning("Skipped incomplete card (SKU: %s) on %s", sku_code or "missing", source_page)
            continue

        records.append({
            "sku_code": sku_code,
            "drug_name": drug_name,
            "therapeutic_area": therapeutic_area,
            "dosage_form": dosage_form,
            "unit_price_usd": unit_price,
            "requires_cold_chain": "cold-chain" in storage.lower(),   # True if text contains "cold-chain"
            "stock_status": stock_status.upper(),                     # "In Stock" -> "IN STOCK"
            "manufacturer": manufacturer,
            "source_page": source_page,                               # which page this card came from
        })

    logger.info("Parsed %d drug card(s) from %s", len(records), source_page)
    return records


# ==========================================================
# Step 9: CSV backup and transactional idempotent load
# ==========================================================
def save_and_load(engine, records, csv_file):
    """Remove duplicates, write the CSV backup, then truncate and load the table."""
    df = pd.DataFrame(records)                      # list of dicts -> table (DataFrame)

    # Keep only the first row for each SKU (sku_code is the primary key)
    df = df.drop_duplicates(subset=["sku_code"], keep="first")

    # Create the output folder if needed, then write the CSV without pandas' row numbers
    csv_file.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(csv_file, index=False)
    logger.info("CSV backup written: %s", csv_file.name)

    # ONE transaction: if the insert fails, the truncate is undone too
    with engine.begin() as conn:
        # Empty the table so re-running never creates duplicates
        conn.execute(text("TRUNCATE TABLE stg_scraped_drug_catalog"))
        # Insert all rows: same transaction connection, append = add to the existing table
        df.to_sql("stg_scraped_drug_catalog", con=conn, if_exists="append", index=False)

    return df                                       # returned so main() can count rows


# ==========================================================
# Main program: runs the steps in order, then Step 10 (summary)
# ==========================================================
def main():
    # Step 2: Read the settings
    config = load_config()
    paths = config["paths"]                         # the [paths] section
    scraping = config["scraping"]                   # the [scraping] section

    # Step 3: Set up logging (the folder comes from log_file in settings.ini)
    log_file = setup_logging(BASE_DIR / paths["log_file"])
    script = Path(__file__).name                    # this script's file name for log messages

    # Log start time and the already-completed steps 1-3
    logger.info("%s started at %s", script, now())
    logger.info("Log file: %s", log_file.name)
    logger.info("step_1: Importing the required Python libraries completed.")
    logger.info("step_2: Reading the configuration file completed.")
    logger.info("step_3: Configuring logging completed.")

    engine = None                                   # so "finally" can check if an engine was created
    try:                                            # any unexpected error below jumps to "except"
        # ---- Step 4: connect ----
        logger.info("step_4: Connecting to PostgreSQL started.")
        db = config["database"]
        # Log connection details (password is deliberately NOT logged)
        logger.info("Database: %s on %s:%s as user %s", db["dbname"], db["host"], db["port"], db["user"])
        engine = get_engine(config)
        with engine.connect():                      # test connection; closes automatically
            logger.info("Database connection established.")
        logger.info("step_4 completed successfully.")

        # ---- Step 5: create the table ----
        sql_file = BASE_DIR / paths["sql_init_file"]    # full path of the SQL file
        logger.info("step_5: Executing %s started.", sql_file.name)
        init_schema(engine, sql_file)               # run the SQL to create the table
        logger.info("step_5 completed successfully.")

        # ---- Step 6: fetch the HTML pages ----
        mode = "local files" if scraping.getboolean("use_local_files") else "HTTP requests"
        logger.info("step_6: Fetching HTML pages using %s started.", mode)
        pages = fetch_pages(scraping)
        if not pages:                               # nothing could be read: stop, database untouched
            logger.error("No HTML pages could be read; table left unchanged")
            return 1
        logger.info("Found %d HTML page(s) to process.", len(pages))
        logger.info("step_6 completed successfully.")

        # ---- Step 7: parse the DOM ----
        logger.info("step_7: Parsing drug cards with BeautifulSoup started.")
        records = []
        for filename, html in pages.items():        # go through each downloaded page
            records.extend(parse_page(html, filename))   # add that page's records to the main list
        if not records:                             # no valid cards: stop so good data isn't wiped
            logger.warning("No valid drug cards found; table left unchanged")
            return 1
        logger.info("step_7 completed successfully.")

        # ---- Step 8: cleaning and normalization (done inside parse_page) ----
        logger.info("step_8: Cleaning and normalizing values started.")
        logger.info("Prices cleaned, cold-chain flags set, missing manufacturers set to UNKNOWN.")
        logger.info("step_8 completed successfully.")

        # ---- Step 9: CSV backup and database load ----
        logger.info("step_9: Saving CSV and loading stg_scraped_drug_catalog started.")
        df = save_and_load(engine, records, BASE_DIR / paths["output_csv"])
        logger.info("step_9 completed successfully.")

        # ---- Step 10: summary ----
        logger.info("step_10: Writing the load summary started.")
        cold_chain = int(df["requires_cold_chain"].sum())   # True counts as 1, so sum = cold-chain items
        # Expected: 2 files parsed | 5 records loaded | 4 cold-chain items
        logger.info("HTML files parsed: %d | Records loaded: %d | Cold-chain items: %d",
                    len(pages), len(df), cold_chain)
        logger.info("step_10 completed successfully.")
        return 0                                    # 0 = success

    except Exception:                               # catch any unexpected error
        logger.exception("Web scraping load failed")    # log message plus full error details
        return 1                                    # 1 = failure

    finally:                                        # always runs, success or failure
        if engine is not None:                      # only if an engine was actually created
            engine.dispose()                        # release all DB connections
            logger.info("Database connection resources released.")
        logger.info("%s completed at %s", script, now())    # log end time


# Runs only when you start this file directly (python scrape_pharma_catalog.py),
# not when another file imports it
if __name__ == "__main__":
    sys.exit(main())                                # pass 0 or 1 to the operating system as exit code
    # End of script