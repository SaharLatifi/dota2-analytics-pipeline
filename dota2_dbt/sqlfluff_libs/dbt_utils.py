def generate_surrogate_key(field_list):
    return "md5('x')"

def date_spine(datepart, start_date, end_date):
    return "select current_date() as date_day"