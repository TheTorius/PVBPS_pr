#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <string_view>
#include <vector>
#include <unistd.h>

int main(int argc, char* argv[]) {
    if (argc < 2) {
        std::fprintf(stderr, "Použití: %s ADRESÁŘ_SKRIPTŮ [SOUBOR [PŘEPÍNAČE_LS]]\n", argv[0]);
        return 64;
    }

    // OpenSSH předá původní požadavek klienta v této proměnné.
    const bool explicit_file = argc >= 3;
    const char* request = explicit_file ? argv[2] : std::getenv("SSH_ORIGINAL_COMMAND");
    const std::string name = request ? request : "";
    if (name.empty() || (explicit_file && (name == "." || name == ".."))
        || std::any_of(name.begin(), name.end(), [](unsigned char ch) {
            return ch == '/' || ch < 32 || ch == 127;
        })) {
        std::fputs("Zadej jeden název akce bez lomítek a řídicích znaků.\n", stderr);
        return 64;
    }

    if (argc > 3 && (name != "ls" || argc > 6 || !std::all_of(argv + 3, argv + argc, [](std::string_view flag) {
            return flag.size() >= 2 && flag.size() <= 4 && flag.front() == '-'
                && flag.find_first_not_of("lah", 1) == std::string_view::npos;
        }))) {
        std::fputs("Přepínače -l, -a a -h jsou dostupné pouze pro ls.\n", stderr);
        return 64;
    }

    if (chdir(argv[1]) == -1) {
        std::perror("Nelze otevřít adresář skriptů");
        return 1;
    }

    std::string script = "./" + name + (explicit_file ? "" : ".sh");
    std::vector<char*> command{script.data()};
    if (argc > 3) {
        command.insert(command.end(), argv + 3, argv + argc);
    }
    command.push_back(nullptr);
    // Skript zdědí výstup, chybový výstup a SSH relaci předá svůj návratový kód.
    execv(script.c_str(), command.data());
    const int code = errno == ENOENT ? 127 : 126;
    std::perror(script.c_str());
    return code;
}
