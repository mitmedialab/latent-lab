import io
import csv

from shared.utils.logging import get_logger

logger = get_logger()

def dict_to_csv_string(data):
    """Convert a list of dictionaries to a CSV string."""
    
    if not data:
        logger.warning("dict_to_csv_string: No data provided")
        return ""
    
    fieldnames = list(data[0].keys())

    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for row in data:
        writer.writerow(row)
    return output.getvalue()


def csv_string_to_dict_list(csv_string: str) -> list[dict]:
    """
    Convert a CSV string to a list of dictionaries.
    Each dictionary represents a row where keys are column names.
    
    Args:
        csv_string: String containing CSV data
        
    Returns:
        List of dictionaries where each dictionary represents a row
    """
    reader = csv.DictReader(io.StringIO(csv_string))
    return list(reader) 