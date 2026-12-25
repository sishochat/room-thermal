"""Constants for Room Thermal Compare."""
DOMAIN = "room_thermal"
CONF_OUTDOOR = "outdoor_sensor"
CONF_ROOMS = "rooms"
CONF_ROOM_NAME = "name"
CONF_TEMP = "temp_sensor"
CONF_POWER = "power_sensor"
CONF_THRESHOLD = "power_threshold"
DEFAULT_THRESHOLD = 50
HISTORY_DAYS = 14
CONF_WEATHER = "weather_entity"
CONF_CLIMATE = "climate_entity"
CONF_AZIMUTH = "window_azimuth"   # degrees clockwise from north, 225 = south-west
CONF_CENTRAL = "central_entities"  # whole-house heating/cooling; hours when all of them are active are skipped
CONF_OFFSET = "temp_offset"       # degrees C added to the room sensor to correct its bias
