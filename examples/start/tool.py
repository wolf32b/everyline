import configparser

config = configparser.ConfigParser()
config.read("tool.ini")
print("colour", config.get("display", "colour", fallback="default"))
print("port", config["server"]["port"])
