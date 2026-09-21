/*
 * Minimal unsigned macOS launcher for the PlugScribe test application.
 *
 * The launcher deliberately resolves every runtime path relative to the app
 * bundle and every user path relative to the current user's home directory.
 * It never reads a repository config file and never copies user recordings.
 */
#include <errno.h>
#include <limits.h>
#include <libgen.h>
#include <pwd.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>
#include <stdint.h>
#include <mach-o/dyld.h>

static int join_path(char *out, size_t capacity, const char *left, const char *right) {
    int written = snprintf(out, capacity, "%s/%s", left, right);
    return written >= 0 && (size_t)written < capacity ? 0 : -1;
}

static int ensure_directory(const char *path) {
    struct stat info;
    if (stat(path, &info) == 0) return S_ISDIR(info.st_mode) ? 0 : -1;
    if (errno != ENOENT) return -1;
    if (mkdir(path, 0700) == 0) return 0;
    if (errno == EEXIST && stat(path, &info) == 0) return S_ISDIR(info.st_mode) ? 0 : -1;
    return -1;
}

/* Create only the known, user-scoped directory chain.  This avoids relying
 * on the source checkout's directory layout while never creating a broad
 * or unresolved path. */
static int ensure_directory_chain(const char *path) {
    char working[PATH_MAX];
    if (snprintf(working, sizeof(working), "%s", path) >= (int)sizeof(working)) return -1;
    char *cursor = working;
    if (*cursor == '/') cursor++;
    for (; *cursor; cursor++) {
        if (*cursor != '/') continue;
        *cursor = '\0';
        if (working[0] && ensure_directory(working) != 0) return -1;
        *cursor = '/';
    }
    return ensure_directory(working);
}

static const char *user_home(void) {
    const char *env_home = getenv("HOME");
    if (env_home && env_home[0] == '/') return env_home;
    struct passwd *entry = getpwuid(getuid());
    return entry ? entry->pw_dir : NULL;
}

int main(int argc, char **argv) {
    (void)argc;
    (void)argv;
    char executable[PATH_MAX];
    uint32_t length = (uint32_t)sizeof(executable);
    if (_NSGetExecutablePath(executable, &length) != 0) return 78;
    char resolved[PATH_MAX];
    if (!realpath(executable, resolved)) return 78;

    char contents[PATH_MAX];
    char *macos_dir = dirname(resolved);
    if (join_path(contents, sizeof(contents), macos_dir, "..") != 0) return 78;
    char resolved_contents[PATH_MAX];
    if (!realpath(contents, resolved_contents)) return 78;
    if (snprintf(contents, sizeof(contents), "%s", resolved_contents) >= (int)sizeof(contents)) return 78;

    char python[PATH_MAX];
    char app_root[PATH_MAX];
    if (join_path(python, sizeof(python), contents,
                  "Frameworks/Python.framework/Versions/3.14/bin/python3") != 0) return 78;
    if (join_path(app_root, sizeof(app_root), contents, "Resources/app") != 0) return 78;

    const char *home = user_home();
    if (!home) return 78;
    char support[PATH_MAX], logs[PATH_MAX], cache[PATH_MAX], config[PATH_MAX];
    if (join_path(support, sizeof(support), home, "Library/Application Support/PlugScribe") != 0) return 78;
    if (join_path(logs, sizeof(logs), home, "Library/Logs/PlugScribe") != 0) return 78;
    if (join_path(cache, sizeof(cache), home, "Library/Caches/PlugScribe") != 0) return 78;
    if (join_path(config, sizeof(config), support, "config.json") != 0) return 78;
    if (ensure_directory_chain(support) != 0 || ensure_directory_chain(logs) != 0 || ensure_directory_chain(cache) != 0) return 78;

    char log_path[PATH_MAX];
    if (join_path(log_path, sizeof(log_path), logs, "app.log") != 0) return 78;
    FILE *log = fopen(log_path, "a");
    if (log) {
        chmod(log_path, 0600);
        dup2(fileno(log), STDOUT_FILENO);
        dup2(fileno(log), STDERR_FILENO);
        fclose(log);
    }

    setenv("PYTHONNOUSERSITE", "1", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    setenv("PYTHONPATH", app_root, 1);
    setenv("PLUGSCRIBE_APP_SUPPORT", support, 1);
    setenv("PLUGSCRIBE_LOG_DIR", logs, 1);
    setenv("PLUGSCRIBE_CACHE_DIR", cache, 1);
    setenv("TMPDIR", cache, 1);
    /* Finder-launched apps do not inherit the interactive shell PATH.  Keep
     * this bounded to conventional macOS tool locations; users can still
     * select explicit binaries in the app's configuration. */
    setenv("PATH", "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", 1);
    if (chdir(app_root) != 0) return 78;

    char *child_argv[] = {
        python, "-m", "plugscribe", "app", "--config", config, "--open", NULL
    };
    execv(python, child_argv);
    return 78;
}
