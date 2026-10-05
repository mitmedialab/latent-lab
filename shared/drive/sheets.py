import gspread
import os
import json
from ..utils.logging import get_logger

# Get logger instance
logger = get_logger()

def get_data_from_google_sheets(url, sheet_name):
    try: 
        # Use JSON credentials from environment variable
        credentials_json = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS_JSON")
        
        if not credentials_json:
            logger.error("GOOGLE_APPLICATION_CREDENTIALS_JSON environment variable not found")
            raise ValueError("Google Sheets access requires credentials. Set GOOGLE_APPLICATION_CREDENTIALS_JSON environment variable with your service account JSON.")
        
        logger.info("Using Google Sheets credentials from GOOGLE_APPLICATION_CREDENTIALS_JSON environment variable")
        try:
            # Parse the JSON to validate it and use directly as dictionary
            credentials_dict = json.loads(credentials_json)
            
            # Use gspread.service_account_from_dict() to eliminate temporary files
            gc = gspread.service_account_from_dict(credentials_dict)
            logger.info("Successfully initialized Google Sheets client with JSON credentials")
            
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON in GOOGLE_APPLICATION_CREDENTIALS_JSON: {e}")
            raise ValueError(f"Invalid JSON format in GOOGLE_APPLICATION_CREDENTIALS_JSON environment variable: {e}")
        except Exception as e:
            logger.error(f"Failed to create Google Sheets client from JSON credentials: {e}")
            raise ValueError(f"Failed to initialize Google Sheets client with JSON credentials: {e}")
            
    except ValueError as err:
        logger.error(f"Google Sheets credentials error: {err}")
        raise
    except Exception as err:
        logger.error(f"Failed to initialize Google Sheets client: {err=}, {type(err)=}")
        raise

    sheet = gc.open_by_url(url)
    data = sheet.worksheet(sheet_name).get_all_values()
    column_names = data[0] if data else []

    output = []
    keys = data[0]
    for row in data[1:]:
        obj = {}
        for i, key in enumerate(keys):
            obj[key] = row[i]
        output.append(obj)

    return output, column_names
