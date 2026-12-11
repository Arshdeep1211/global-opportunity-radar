import math


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def within_radius(company, latitude, longitude, radius_km):
    if company.latitude is None or company.longitude is None:
        return False
    distance = haversine_km(latitude, longitude, company.latitude, company.longitude)
    company.distance_km = round(distance, 3)
    return distance <= radius_km
