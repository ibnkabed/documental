// Documental's one door to llama.cpp: load a model, write from a prompt, close. Compiled against
// llama.h of the same build as llama.dll, so its structs are never guessed.
#include "llama.h"
#include "ggml-backend.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#define API __declspec(dllexport)
#else
#define API __attribute__((visibility("default")))
#endif
struct one { struct llama_model *m; struct llama_context *c; int nctx, nbatch; char device[256]; };
static char last_error[512];
static void keep(enum ggml_log_level level, const char *text, void *user) { (void)user; if (level == GGML_LOG_LEVEL_ERROR) { strncpy(last_error, text, 511); } }
API const char *dl_error(void) { return last_error; }
API void *dl_open(const char *backends, const char *path, int layers, int ctx, int lanes) {
    static int ready = 0;
    if (!ready) { llama_log_set(keep, NULL); ggml_backend_load_all_from_path(backends); llama_backend_init(); ready = 1; }
    last_error[0] = 0;
    struct llama_model_params mp = llama_model_default_params();
    mp.n_gpu_layers = layers;
    struct one *o = calloc(1, sizeof *o);
    if (!o) return NULL;
    o->m = llama_model_load_from_file(path, mp);
    if (!o->m) { free(o); return NULL; }
    struct llama_context_params cp = llama_context_default_params();
    cp.n_ctx = ctx; cp.n_seq_max = lanes; cp.kv_unified = true; cp.n_batch = 512; cp.n_ubatch = 512; cp.n_threads = 6; cp.n_threads_batch = 6;
    o->c = llama_init_from_model(o->m, cp);
    if (!o->c) { llama_model_free(o->m); free(o); return NULL; }
    o->nctx = ctx; o->nbatch = 512;
    strcpy(o->device, "CPU");
    for (size_t i = 0; layers != 0 && i < ggml_backend_dev_count(); i++) {
        ggml_backend_dev_t d = ggml_backend_dev_get(i);
        if (ggml_backend_dev_type(d) != GGML_BACKEND_DEVICE_TYPE_CPU) { strncpy(o->device, ggml_backend_dev_description(d), 255); break; }
    }
    return o;
}
API const char *dl_device(void *h) { return ((struct one *)h)->device; }
API const char *dl_template(void *h) { const char *t = llama_model_chat_template(((struct one *)h)->m, NULL); return t ? t : ""; }
API int dl_count(void *h, const char *text) {
    const struct llama_vocab *v = llama_model_get_vocab(((struct one *)h)->m);
    return -llama_tokenize(v, text, (int)strlen(text), NULL, 0, true, true);
}
// Returns tokens written; -1 the prompt does not fit, -2 a failure. `say` gets each piece and returns 1 to stop.
API int dl_write(void *h, const char *prompt, float temp, float top_p, int top_k, float rep, unsigned seed, int max, int (*say)(const char *, int)) {
    struct one *o = h;
    const struct llama_vocab *v = llama_model_get_vocab(o->m);
    int n = -llama_tokenize(v, prompt, (int)strlen(prompt), NULL, 0, true, true);
    if (n <= 0 || n + 16 > o->nctx) return -1;
    llama_token *t = malloc(n * sizeof *t);
    if (!t) return -2;
    llama_tokenize(v, prompt, (int)strlen(prompt), t, n, true, true);
    llama_memory_clear(llama_get_memory(o->c), true);
    int out = 0, fail = 0;
    for (int i = 0; i < n && !fail; i += o->nbatch) {
        int k = n - i < o->nbatch ? n - i : o->nbatch;
        if (llama_decode(o->c, llama_batch_get_one(t + i, k))) fail = 1;
        if (!fail && say("", 0)) { free(t); return 0; }
    }
    free(t);
    if (fail) return -2;
    struct llama_sampler *s = llama_sampler_chain_init(llama_sampler_chain_default_params());
    if (rep != 1.0f) llama_sampler_chain_add(s, llama_sampler_init_penalties(llama_vocab_n_tokens(v), 64, rep, 0, 0));
    if (temp <= 0) llama_sampler_chain_add(s, llama_sampler_init_greedy());
    else {
        if (top_k > 0) llama_sampler_chain_add(s, llama_sampler_init_top_k(top_k));
        llama_sampler_chain_add(s, llama_sampler_init_top_p(top_p, 1));
        llama_sampler_chain_add(s, llama_sampler_init_temp(temp));
        llama_sampler_chain_add(s, llama_sampler_init_dist(seed));
    }
    while (out < max && n + out + 1 < o->nctx) {
        llama_token id = llama_sampler_sample(s, o->c, -1);
        if (llama_vocab_is_eog(v, id)) break;
        char piece[512];
        int len = llama_token_to_piece(v, id, piece, sizeof piece, 0, false);
        out++;
        if (len > 0 && say(piece, len)) break;
        if (llama_decode(o->c, llama_batch_get_one(&id, 1))) { out = -2; break; }
    }
    llama_sampler_free(s);
    return out;
}
// Many requests at once, `lanes` at a time in one shared context: the card reads its memory once for all of them.
// `most[i]` bounds the answer of request i and becomes its count of tokens (-1: too long, -2: a failure).
// `say(i, piece, n)` gets each piece; n = 0 means request i has ended, and an answer of 1 stops them all.
struct lane { int who, at, left, last, spot; llama_token *t; int n; struct llama_sampler *s; };
API int dl_many(void *h, const char **prompts, int *most, int count, int lanes, float temp, float top_p, int top_k, float rep, unsigned seed, int (*say)(int, const char *, int)) {
    struct one *o = h;
    const struct llama_vocab *v = llama_model_get_vocab(o->m);
    struct lane L[16];
    if (lanes > 16) lanes = 16;
    for (int i = 0; i < lanes; i++) { L[i].who = -1; L[i].t = NULL; L[i].s = NULL; }
    llama_memory_t mem = llama_get_memory(o->c);
    llama_memory_clear(mem, true);
    struct llama_batch b = llama_batch_init(o->nbatch, 0, 1);
    int next = 0, live = 0, held = 0, result = 0;
    int *need = calloc(count + 1, sizeof *need), *out = calloc(count + 1, sizeof *out);
    while (need && out && (next < count || live) && !result) {
        for (int i = 0; i < lanes && next < count; i++) {   // a free lane takes the next request, if the context has room
            if (L[i].who >= 0) continue;
            int n = -llama_tokenize(v, prompts[next], (int)strlen(prompts[next]), NULL, 0, true, true);
            if (n <= 0 || n + 16 > o->nctx) { most[next] = -1; say(next, "", 0); next++; i--; continue; }
            if (n + most[next] > o->nctx) most[next] = o->nctx - n;
            need[next] = n + most[next];
            if (held + need[next] > o->nctx) break;
            struct lane *l = &L[i];
            l->t = malloc(n * sizeof *l->t);
            if (!l->t) { result = -2; break; }
            llama_tokenize(v, prompts[next], (int)strlen(prompts[next]), l->t, n, true, true);
            l->who = next; l->n = n; l->at = 0; l->left = most[next]; l->last = -1; l->spot = -1;
            l->s = llama_sampler_chain_init(llama_sampler_chain_default_params());
            if (rep > 1.0f) llama_sampler_chain_add(l->s, llama_sampler_init_penalties(llama_vocab_n_tokens(v), 64, rep, 0, 0));
            if (temp <= 0) llama_sampler_chain_add(l->s, llama_sampler_init_greedy());
            else {
                if (top_k > 0) llama_sampler_chain_add(l->s, llama_sampler_init_top_k(top_k));
                llama_sampler_chain_add(l->s, llama_sampler_init_top_p(top_p, 1));
                llama_sampler_chain_add(l->s, llama_sampler_init_temp(temp));
                llama_sampler_chain_add(l->s, llama_sampler_init_dist(seed));
            }
            held += need[next]; live++; next++;
        }
        b.n_tokens = 0;
        for (int pass = 0; pass < 2; pass++)   // the answers going on first, then what the new requests say
            for (int i = 0; i < lanes; i++) {
                struct lane *l = &L[i];
                if (l->who < 0 || (l->last >= 0) != (pass == 0)) continue;
                while (b.n_tokens < o->nbatch) {
                    int k = b.n_tokens, end = pass == 0 || l->at == l->n - 1;
                    b.token[k] = pass == 0 ? l->last : l->t[l->at];
                    b.pos[k] = l->at; b.n_seq_id[k] = 1; b.seq_id[k][0] = i; b.logits[k] = (int8_t)end;
                    b.n_tokens++; l->at++;
                    if (end) { l->spot = k; break; }
                }
            }
        if (!b.n_tokens) break;
        if (llama_decode(o->c, b)) { result = -2; break; }
        for (int i = 0; i < lanes; i++) {
            struct lane *l = &L[i];
            if (l->who < 0 || l->spot < 0) continue;
            llama_token id = llama_sampler_sample(l->s, o->c, l->spot);
            l->spot = -1;
            int over = llama_vocab_is_eog(v, id);
            if (!over) {
                char piece[512];
                int len = llama_token_to_piece(v, id, piece, sizeof piece, 0, false);
                out[l->who]++; l->last = id;
                if (len > 0 && say(l->who, piece, len)) result = 1;
                over = out[l->who] >= l->left;
            }
            if (over) {
                most[l->who] = out[l->who]; held -= need[l->who]; live--;
                if (say(l->who, "", 0)) result = 1;
                llama_memory_seq_rm(mem, i, -1, -1);
                llama_sampler_free(l->s); free(l->t); l->s = NULL; l->t = NULL; l->who = -1;
            }
        }
    }
    for (int i = 0; i < lanes; i++) if (L[i].who >= 0) { llama_sampler_free(L[i].s); free(L[i].t); }
    llama_batch_free(b); free(need); free(out);
    return result;
}
API void dl_close(void *h) { struct one *o = h; if (!o) return; llama_free(o->c); llama_model_free(o->m); free(o); }
