import json
import sys
import os
from pathlib import Path
from dateutil.parser import parse
import pandas as pd
from tqdm import tqdm
from datetime import datetime
import re
from typing import List, Dict, Any

from shared.ai_client import get_chat_completion_response, get_chat_model


def get_date_format(example_data):
    messages = [
        {
            "role": "user",
            "content": "This is a list of dates. I am going to use the strptime() function in Python to parse these dates, but I need to find out what format these dates are written in. Can you respond with the Python format code that can be used as an argument into strptime() to parse these dates? Respond with only the format code printed one single time only. DO NOT under any circumstance use quotes to surround the format code - only return the code itself.\n"
            + json.dumps(example_data),
        }
    ]

    date_format = get_chat_completion_response(
        model=get_chat_model(),
        messages=messages,
        temperature=0,
    )
    return date_format


def get_format_code(data, num_examples):
    example_data = data[:num_examples]

    dates = [item["date"] for item in example_data if "date" in item]
    if len(dates) == 0:
        return None
    return get_date_format(dates)


def create_date_parser(data, num_examples):
    format_code = get_format_code(data, num_examples)

    if format_code is None:
        # Fallback: try dateutil parser for flexible parsing
        def fallback_parse_date(date_str):
            if not isinstance(date_str, str) or not date_str.strip():
                return None
            try:
                return parse(date_str)  # Returns datetime object
            except (ValueError, TypeError):
                return None
        return fallback_parse_date

    format_code = format_code.strip("'\"")

    def parse_date(date_str):
        if not isinstance(date_str, str) or not date_str.strip():
            return None
        try:
            return datetime.strptime(date_str, format_code)  # Return datetime object, not ISO string
        except ValueError:
            # Fallback to dateutil if strptime fails
            try:
                return parse(date_str)
            except (ValueError, TypeError):
                return None

    return parse_date

