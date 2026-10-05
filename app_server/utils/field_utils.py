def convert_fields(data, field_map):
    """
    Convert fields in data based on a field mapping.
    
    Args:
        data: List of dictionaries representing rows of data
        field_map: Dictionary mapping new field names to original field names
        
    Returns:
        List of dictionaries with converted field names
    """
    output = []
    for row in data:
        obj = {}
        for key, value in field_map.items():
            if value is None:
                obj[key] = None
            elif value in row:
                obj[key] = row[value]
            else:
                obj[key] = None
        output.append(obj)
    return output 