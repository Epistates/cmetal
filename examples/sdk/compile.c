/* Example embedding host. Redirect stdout to save the generated object. */
#include <cmetal.h>
#include <stdio.h>
#include <string.h>

static int diagnostic(cmetal_result *result) {
    cmetal_bytes message = cmetal_result_stderr(result);
    if (message.size) fwrite(message.data, 1, message.size, stderr);
    else fputs("could not compile with CMetal\n", stderr);
    cmetal_result_destroy(result);
    return 1;
}

int main(int argc, char **argv) {
    uint32_t mode = CMETAL_MODE_METAL;
    if (argc == 2 && !strcmp(argv[1], "--cpu")) mode = CMETAL_MODE_CPU;
    else if (argc == 2 && !strcmp(argv[1], "--verify")) mode = CMETAL_MODE_VERIFY;
    else if (argc != 1) {
        fputs("usage: embed [--cpu | --verify] > program.o\n", stderr);
        return 1;
    }
    if (cmetal_abi_version() != CMETAL_ABI_VERSION) {
        fputs("incompatible CMetal ABI\n", stderr);
        return 1;
    }
    cmetal_result *error = NULL;
    cmetal_session *session = cmetal_session_create(mode, NULL, &error);
    if (!session) return diagnostic(error);

    const char source[] = "#include <stdio.h>\nint main(void) { puts(\"Hello from CMetal\"); return 0; }";
    const char *flags[] = {"-std=c11", "-O2"};
    cmetal_result *result = cmetal_compile(session, "hello.c", source, sizeof(source) - 1, 2, flags);
    cmetal_session_destroy(session);
    if (cmetal_result_status(result)) return diagnostic(result);
    cmetal_bytes object = cmetal_result_object(result);
    int ok = fwrite(object.data, 1, object.size, stdout) == object.size && !fflush(stdout);
    cmetal_result_destroy(result);
    return ok ? 0 : 1;
}
