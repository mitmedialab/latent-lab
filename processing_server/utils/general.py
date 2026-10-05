"""
General utility functions for the processing server.

This module provides common utility functions used across the processing server,
including file operations, logging, and data processing helpers.
"""

import os
import sys
import json
import csv
from pathlib import Path
from typing import Dict, List, Any, Optional, Union, Tuple
from datetime import datetime

from shared.utils.logging import get_logger

# Initialize logger
logger = get_logger()


def append_to_jsonl(str, filename):
    with open(filename, "a") as f:
        f.write(str + "\n")


def delete_file(filename):
    try:
        os.remove(filename)
    except OSError:
        pass


def clear_file(filename):
    open(filename, "w").close()


def get_json(file_name: str):
    file = open(file_name)
    data = json.load(file)
    file.close()
    return data


def get_csv_as_json(file_name: str):
    with open(file_name, newline="") as csvfile:
        reader = csv.DictReader(csvfile)
        return [dict(row, id=i) for i, row in enumerate(reader)]



