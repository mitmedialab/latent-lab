import json
import os
import pickle


def get_json(file_name: str):
    file = open(file_name)
    data = json.load(file)
    file.close()
    return data


def save_json(file_name: str, data: any):
    json_str = json.dumps(data, indent=4)
    with open(file_name, "w") as outfile:
        outfile.write(json_str)
    return


def save_pkl(file_name: str, data: any):
    with open(file_name, "wb") as f:
        pickle.dump(data, f)
    return
