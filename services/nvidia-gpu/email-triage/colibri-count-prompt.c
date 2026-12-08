#define _GNU_SOURCE
#define QWEN38_NO_MAIN
#include "qwen38.c"

/* Read the exact prompt text on stdin. Keep the engine and GPU out of this process. */
int main(int argc, char **argv) {
    static char prompt[262144];
    if (argc != 2 || load_tokenizer(argv[1]) != 0) return 1;
    const size_t length = fread(prompt, 1, sizeof prompt, stdin);
    if (ferror(stdin) || length == sizeof prompt) {
        free_tokenizer();
        return 1;
    }
    int *ids = NULL;
    int count = 0;
    encode_text_n(prompt, length, &ids, &count);
    printf("%d\n", count);
    free(ids);
    free_tokenizer();
    return 0;
}
