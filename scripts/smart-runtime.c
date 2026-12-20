// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* One-shot QuickJS worker. No std/os modules, loader, or host functions. */
#include <stdio.h>
#include <stdlib.h>
#include "quickjs.h"

#define INPUT_LIMIT (4u * 1024 * 1024)
#define OUTPUT_LIMIT (2u * 1024 * 1024)

int main(void)
{
    int status = EXIT_FAILURE;
    char *script = malloc(INPUT_LIMIT + 1u);
    if (!script)
        return status;
    size_t length = fread(script, 1, INPUT_LIMIT + 1u, stdin);
    if (!length || length > INPUT_LIMIT || ferror(stdin))
        goto free_script;
    script[length] = '\0';

    JSRuntime *runtime = JS_NewRuntime();
    if (!runtime)
        goto free_script;
    JS_SetMemoryLimit(runtime, 96u * 1024 * 1024);
    JS_SetMaxStackSize(runtime, 1024u * 1024);
    JSContext *context = JS_NewContext(runtime);
    if (!context)
        goto free_runtime;

    JSValue result = JS_Eval(context, script, length, "<smart>", JS_EVAL_TYPE_GLOBAL);
    if (JS_IsString(result)) {
        size_t size;
        const char *output = JS_ToCStringLen(context, &size, result);
        if (output) {
            if (size && size <= OUTPUT_LIMIT && fwrite(output, 1, size, stdout) == size && !fflush(stdout))
                status = EXIT_SUCCESS;
            JS_FreeCString(context, output);
        }
    }
    JS_FreeValue(context, result);
    JS_FreeContext(context);
free_runtime:
    JS_FreeRuntime(runtime);
free_script:
    free(script);
    if (status != EXIT_SUCCESS)
        fputs("SMART worker could not return a bounded result.\n", stderr);
    return status;
}
