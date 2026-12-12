CC = x86_64-w64-mingw32-gcc
CFLAGS = -O2 -Wall -Wextra -Werror

all: fl-window.exe fl-notes-window.exe fl-curve-window.exe

fl-window.exe: fl_window.c state_filename.h
	$(CC) $(CFLAGS) -municode -o $@ $< -lgdi32

.PHONY: all

fl-notes-window.exe: notes_window.c fl_window.c state_filename.h
	$(CC) $(CFLAGS) -municode -o $@ $< -lgdi32

fl-curve-window.exe: curve_window.c fl_window.c state_filename.h
	$(CC) $(CFLAGS) -municode -o $@ $< -lgdi32
