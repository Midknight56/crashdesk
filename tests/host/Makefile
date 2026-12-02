# SPDX-License-Identifier: Apache-2.0
CC := gcc
.PHONY: test
test:
	@set -e; bin=$$(mktemp); trap 'rm -f "$$bin"' EXIT; \
	$(CC) -std=c11 -Wall -Wextra -Werror ../../agent/core/*.c test_contract.c -o "$$bin"; \
	"$$bin"
