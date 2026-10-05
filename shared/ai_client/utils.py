import json
import logging
import tiktoken
import base64

def content_to_base64img(blob):
    """Convert blob content to base64 image string."""
    if isinstance(blob, bytes):
        content = blob
    else:
        content = blob.download_as_bytes()
    return base64.b64encode(content).decode("utf-8")


def append_to_jsonl(data, filename: str) -> None:
    """Append a json payload to the end of a jsonl file."""
    json_string = json.dumps(data)
    with open(filename, "a") as f:
        f.write(json_string + "\n")


def num_tokens_consumed_from_request(
    request_json: dict,
    token_encoding_name: str,
):
    """Calculate the number of tokens consumed by a request."""
    encoding = tiktoken.get_encoding(token_encoding_name)
    
    # Different request types have different token usage patterns
    if "messages" in request_json:
        # Chat completion request
        num_tokens = 0
        for message in request_json["messages"]:
            # Count tokens in the content
            if "content" in message:
                num_tokens += len(encoding.encode(message["content"]))
            # Count tokens in the role (usually small)
            num_tokens += len(encoding.encode(message.get("role", "")))
        # Add a small constant for model overhead
        num_tokens += 3
        return num_tokens
    
    elif "input" in request_json:
        # Embedding request
        return len(encoding.encode(request_json["input"]))
        
    elif "prompt" in request_json:
        # Completion request
        return len(encoding.encode(request_json["prompt"]))
        
    else:
        # Unknown request type
        return 100  # Return a conservative default value


def validate_request_file(filepath: str) -> bool:
    """Validate that a request file is properly formatted."""
    try:
        with open(filepath, 'r') as f:
            for line_num, line in enumerate(f, 1):
                if line.strip():  # Skip empty lines
                    try:
                        json.loads(line)
                    except json.JSONDecodeError as e:
                        logging.error(f"Invalid JSON on line {line_num}: {e}")
                        return False
        return True
    except FileNotFoundError:
        logging.error(f"File not found: {filepath}")
        return False
    except Exception as e:
        logging.error(f"Error validating file: {e}")
        return False


def task_id_generator_function():
    """Generate integer IDs starting from 0."""
    task_id = 0
    while True:
        yield task_id
        task_id += 1 