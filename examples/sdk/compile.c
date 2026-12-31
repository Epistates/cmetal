/* Example embedding host. Redirect stdout to save the generated object. */
#include <metalc.h>
#include <stdio.h>
#include <string.h>

static int diagnostic(metalc_result *result) {
    metalc_bytes message = metalc_result_stderr(result);
    if (message.size) fwrite(message.data, 1, message.size, stderr);
    else fputs("could not compile with MetalC\n", stderr);
    metalc_result_destroy(result);
    return 1;
}

int main(int argc, char **argv) {
    uint32_t mode = METALC_MODE_METAL;
    if (argc == 2 && !strcmp(argv[1], "--cpu")) mode = METALC_MODE_CPU;
    else if (argc == 2 && !strcmp(argv[1], "--verify")) mode = METALC_MODE_VERIFY;
    else if (argc != 1) {
        fputs("usage: embed [--cpu | --verify] > program.o\n", stderr);
        return 1;
    }
    if (metalc_abi_version() != METALC_ABI_VERSION) {
        fputs("incompatible MetalC ABI\n", stderr);
        return 1;
    }
    metalc_result *error = NULL;
    metalc_session *session = metalc_session_create(mode, NULL, &error);
    if (!session) return diagnostic(error);

    const char source[] = "#include <stdio.h>\nint main(void) { puts(\"Hello from MetalC\"); return 0; }";
    const char *flags[] = {"-std=c11", "-O2"};
    metalc_result *result = metalc_compile(session, "hello.c", source, sizeof(source) - 1, 2, flags);
    metalc_session_destroy(session);
    if (metalc_result_status(result)) return diagnostic(result);
    metalc_bytes object = metalc_result_object(result);
    int ok = fwrite(object.data, 1, object.size, stdout) == object.size && !fflush(stdout);
    metalc_result_destroy(result);
    return ok ? 0 : 1;
}
