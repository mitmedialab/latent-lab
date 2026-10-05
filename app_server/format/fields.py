import json
import re

from shared.ai_client import get_chat_completion_response, get_chat_model


def get_response(client, data, query):
    messages = [
        {
            "role": "user",
            "content": query + " " + json.dumps(data),
        },
    ]
    return get_chat_completion_response(
        client,
        model=get_chat_model(),
        messages=messages,
        temperature=0,
    )


def get_text_field(client, example_data):
    query = "This is a JSON object. Which field provides the most detailed explanation of what it is? This field will be used to create an embedding of the whole object. This is usually a description, summary, or abstract of the object, but can be something else similar. Respond with only the name of the field and no other information.  Do not use quotes."
    return get_response(client, example_data, query)


def get_identifier_field(client, example_data):
    query = "This is a JSON object. Which field is the best unique identifier for the whole object? Respond with only the name of the field and no other information. Do not use quotes."
    return get_response(client, example_data, query)


def get_title_field(client, example_data):
    query = "This is a JSON object. Which field is best described as the title of the whole object? Respond with only the name of the field and no other information. Do not use quotes."
    return get_response(client, example_data, query)


def get_date_field(client, example_data):
    query = "This is a JSON object. Which field is the date associated with when the object was created? If there are multiple date created fields, use the one with the most amount of information. Respond with only the name of the field and no other information. Do not use quotes."
    return get_response(client, example_data, query)


def get_color_field(client, example_data):
    query = "This is a JSON object. Which field is a categorical field that could be interesting to slice the data by? Do not use quotes."
    return get_response(client, example_data, query)


def extract_fields(client, example_data):
    fields = {
        "identifier": get_identifier_field(client, example_data),
        "title": get_title_field(client, example_data),
        "text": get_text_field(client, example_data),
        "date": get_date_field(client, example_data),
        "group": get_color_field(client, example_data),
        "all_fields": list(example_data.keys()),
    }
    return fields
