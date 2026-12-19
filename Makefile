# Root-level Makefile for toralizer
# =====================================

# You can override installation directories with:
#   make PREFIX=/your/install/path
PREFIX        ?= /usr/local
BINDIR        := $(PREFIX)/bin
LIBDIR        := $(PREFIX)/lib/toralizer

# Directories for source, headers, objects, and build outputs
SRC_DIR       := src
INCLUDE_DIR   := include
OBJ_DIR       := obj
BUILD_DIR     := build

# Filenames
SO_NAME       := toralizer.so
# Optional source script in repo root (if absent, build/toralize.sh is used)
SCRIPT_SRC    := toralize.sh
# Wrapper script name within build dir
SCRIPT_NAME   := toralize.sh

# Compiler settings
CC            := gcc
CFLAGS        := -Wall -Wextra -fPIC -I$(INCLUDE_DIR) $(EXTRA_CFLAGS)
LDFLAGS       := -shared
LDLIBS        := -ldl

# Gather sources and corresponding object files
SRCS          := $(wildcard $(SRC_DIR)/*.c)
OBJS          := $(patsubst $(SRC_DIR)/%.c,$(OBJ_DIR)/%.o,$(SRCS))

# Default targets
.PHONY: all clean install uninstall check check-asan
all: $(BUILD_DIR) $(OBJ_DIR) \
	$(BUILD_DIR)/$(SO_NAME) \
	$(BUILD_DIR)/$(SCRIPT_NAME)

# Create dirs as needed
$(OBJ_DIR):
	mkdir -p $(OBJ_DIR)
$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

# Compile each source into position-independent object
$(OBJ_DIR)/%.o: $(SRC_DIR)/%.c | $(OBJ_DIR)
	$(CC) $(CFLAGS) -c $< -o $@

# Link shared library into build dir
$(BUILD_DIR)/$(SO_NAME): $(OBJS) | $(BUILD_DIR)
	$(CC) $(LDFLAGS) -o $@ $(OBJS) $(LDLIBS)

# Copy shell wrapper if present in root, else assume it's already in build/
ifeq ($(wildcard $(SCRIPT_SRC)),)
$(BUILD_DIR)/$(SCRIPT_NAME): | $(BUILD_DIR)
	@echo "Using existing $(BUILD_DIR)/$(SCRIPT_NAME)"
else
$(BUILD_DIR)/$(SCRIPT_NAME): $(SCRIPT_SRC) | $(BUILD_DIR)
	cp $< $@
	chmod +x $@
endif

# Build, check the library exports connect(), and run the fake-proxy tests
check: all
	nm -D --defined-only $(BUILD_DIR)/$(SO_NAME) | grep -qE ' T connect$$'
	@echo "OK: $(BUILD_DIR)/$(SO_NAME) exports connect"
	python3 tests/test_socks5.py $(BUILD_DIR)/$(SO_NAME)

# Same tests against an AddressSanitizer build of the library
ASAN_SO       := $(OBJ_DIR)/toralizer-asan.so
check-asan: $(SRCS) | $(OBJ_DIR)
	$(CC) $(CFLAGS) -fsanitize=address -fno-omit-frame-pointer -g \
		-shared -o $(ASAN_SO) $(SRCS) $(LDLIBS)
	ASAN_OPTIONS=detect_leaks=0 PRELOAD_PREFIX="$$($(CC) -print-file-name=libasan.so)" \
		python3 tests/test_socks5.py $(ASAN_SO)

# Remove only objects and the shared object; leave the script intact
clean:
	rm -rf $(OBJ_DIR)
	rm -f $(BUILD_DIR)/$(SO_NAME)

# Install to system locations (use sudo if needed)
install: all
	@echo "Installing to $(PREFIX)..."
	# install library under libdir
	install -d $(DESTDIR)$(LIBDIR)
	install -m 755 $(BUILD_DIR)/$(SO_NAME) $(DESTDIR)$(LIBDIR)/
	# also install the .so next to the wrapper so script can find it
	install -d $(DESTDIR)$(BINDIR)
	install -m 755 $(BUILD_DIR)/$(SO_NAME) $(DESTDIR)$(BINDIR)/toralizer.so
	# install wrapper script
	install -m 755 $(BUILD_DIR)/$(SCRIPT_NAME) $(DESTDIR)$(BINDIR)/toralize
	@echo "Installed library to $(LIBDIR) and $(BINDIR), and wrapper to $(BINDIR)/toralize"

# Remove installed files
uninstall:
	@echo "Removing installed files from $(PREFIX)..."
	rm -f $(DESTDIR)$(BINDIR)/toralize
	rm -f $(DESTDIR)$(BINDIR)/toralizer.so
	rm -rf $(DESTDIR)$(LIBDIR)
	@echo "Uninstalled."

