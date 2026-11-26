#define UNICODE
#define _UNICODE
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

int WINAPI WinMain(HINSTANCE instance, HINSTANCE previous, LPSTR command_line, int show)
{
    (void)instance;
    (void)previous;
    (void)command_line;
    (void)show;

    WCHAR exe_path[32768];
    DWORD length = GetModuleFileNameW(NULL, exe_path, (DWORD)(sizeof(exe_path) / sizeof(exe_path[0])));
    if (length == 0 || length >= (DWORD)(sizeof(exe_path) / sizeof(exe_path[0]))) {
        MessageBoxW(NULL, L"Не удалось определить каталог приложения.", L"YM Downloader", MB_ICONERROR);
        return 1;
    }

    WCHAR *slash = wcsrchr(exe_path, L'\\');
    if (slash != NULL) {
        *slash = L'\0';
    }

    WCHAR command[32768];
    int written = _snwprintf(
        command,
        (sizeof(command) / sizeof(command[0])) - 1,
        L"\"%s\\runtime\\pythonw.exe\" -X utf8 -m ymdownloader",
        exe_path
    );
    if (written < 0 || written >= (int)(sizeof(command) / sizeof(command[0]))) {
        MessageBoxW(NULL, L"Слишком длинный путь к приложению.", L"YM Downloader", MB_ICONERROR);
        return 1;
    }
    command[sizeof(command) / sizeof(command[0]) - 1] = L'\0';

    STARTUPINFOW startup;
    PROCESS_INFORMATION process;
    ZeroMemory(&startup, sizeof(startup));
    startup.cb = sizeof(startup);
    startup.dwFlags = STARTF_USESHOWWINDOW;
    startup.wShowWindow = SW_HIDE;
    ZeroMemory(&process, sizeof(process));

    if (!CreateProcessW(
            NULL,
            command,
            NULL,
            NULL,
            FALSE,
            0,
            NULL,
            exe_path,
            &startup,
            &process)) {
        MessageBoxW(
            NULL,
            L"Не удалось запустить YM Downloader.\n"
            L"Проверьте, что папка runtime распакована рядом с этим файлом.",
            L"YM Downloader",
            MB_ICONERROR
        );
        return 1;
    }

    CloseHandle(process.hThread);
    WaitForSingleObject(process.hProcess, INFINITE);
    CloseHandle(process.hProcess);
    return 0;
}
