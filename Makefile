# SPDX-License-Identifier: Apache-2.0
ARCH ?= x86_64
VARIANT_x86_64 := gcc_ntox86_64
VARIANT_aarch64 := gcc_ntoaarch64le
VARIANT := $(VARIANT_$(ARCH))
ifeq ($(VARIANT),)
$(error unsupported ARCH '$(ARCH)')
endif
OUT ?= /tmp/crashdesk-$(shell id -u)/$(notdir $(CURDIR))/$(ARCH)
ifneq ($(filter $(CURDIR) $(CURDIR)/%,$(abspath $(OUT))),)
$(error OUT must be outside this checkout)
endif
CC := qcc -V$(VARIANT)
CXX := q++ -V$(VARIANT)
FLAGS := -g -O0 -fno-omit-frame-pointer -Wall -Wextra -Werror -Wl,--build-id
SAMPLES := samples/crashers
NAMES := null_write stack_overflow abort_call bad_free divide_zero second_thread shared_library cpp_throw kill_signal
AGENT := $(wildcard agent/core/*.c agent/qnx/*.c)

.PHONY: all aarch64
all: $(OUT)/crashd $(addprefix $(OUT)/,$(NAMES))
aarch64:
	$(MAKE) ARCH=aarch64 all

$(OUT):
	mkdir -p "$@"

$(OUT)/crashd: $(AGENT) agent/core/capsule.h | $(OUT)
	$(CC) $(FLAGS) $(AGENT) -o "$@"

$(OUT)/%: $(SAMPLES)/%.c | $(OUT)
	$(CC) $(FLAGS) "$<" -o "$@"

$(OUT)/libfixture.so: $(SAMPLES)/fixture_library.c | $(OUT)
	$(CC) $(FLAGS) -fPIC -shared "$<" -o "$@"

$(OUT)/shared_library: $(SAMPLES)/shared_library.c $(OUT)/libfixture.so
	$(CC) $(FLAGS) "$<" -L"$(OUT)" -lfixture -o "$@"

$(OUT)/cpp_throw: $(SAMPLES)/cpp_throw.cpp | $(OUT)
	$(CXX) $(FLAGS) "$<" -o "$@"
