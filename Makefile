# Rootful iOS 9.0 / ARMv7, intended for iPad2,1 with jailbreak.
ARCHS = armv7
TARGET = iphone:clang:10.3:9.0
FINALPACKAGE = 1
include $(THEOS)/makefiles/common.mk

TOOL_NAME = opencode-legacy
opencode-legacy_FILES = src/main.m
opencode-legacy_CFLAGS = -fobjc-arc -fblocks -Os -Wall -Wextra -Werror=unguarded-availability
opencode-legacy_FRAMEWORKS = Foundation
opencode-legacy_INSTALL_PATH = /usr/bin
include $(THEOS_MAKE_PATH)/tool.mk
