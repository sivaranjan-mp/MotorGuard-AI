import os

Import("env")

config_path = os.path.join(env.subst("$PROJECT_INCLUDE_DIR"), "config.h")
if os.path.isfile(config_path):
    env.Append(CPPDEFINES=[("MOTORGUARD_USE_LOCAL_CONFIG", 1)])
