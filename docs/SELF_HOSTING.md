# Self-hosting the open models: what the server has, what Gemma 4 31B needs

**Checked:** 15 Dec 2026, 15:02 IST, read-only over SSH (nothing installed or changed).

## What indev.eko.in has

| | Found |
|---|---|
| Machine | Dell PowerEdge R730 |
| CPU | 2 × Intel Xeon E5-2650 v3 (2014, Haswell, AVX2, no AVX-512): 20 cores / 40 threads, 2.3 GHz |
| RAM | 125 GB (120 GB free at the check), 15 GB swap |
| GPU | **None usable**: `nvidia-smi` not found; the only display device is the board's Matrox G200eR2 |
| Disk | 1.8 TB, 805 GB free |
| Ollama | Installed (`/usr/local/bin/ollama`, server 0.40.13, client 0.34.4). Models: `gpt-oss:20b` (13 GB, MXFP4), `smriti-bakeoff-gpt-oss-20b` (another project's), `qwen2.5:7b` (4.7 GB, Q4_K_M), `bge-m3` (embeddings). Server answers on localhost:11434 |
| vLLM | Not installed |
| Load | Load average 40 on 40 threads at the check (4 minutes after a reboot): the machine is shared and was busy |

So today the server can only run models on CPU, and Ollama is already there (used by another project too).

## What Gemma 4 31B needs

Estimates from the model size and memory bandwidth, not measured. A review here is about 4,900 tokens in; out
is about 2,700 tokens with Gemma's thinking on (measured on the Gemini API today) or about 500-900 with it off.

| Precision | Weights | GPU memory to plan for (weights + 8-16k context) | GPUs that fit |
|---|---|---|---|
| 4-bit (Q4_K_M / AWQ) | about 19 GB | **24 GB** (tight), 32-48 GB comfortable | L4 24 GB, RTX 4090 24 GB, A10 24 GB; better L40S 48 GB |
| 8-bit (Q8 / FP8) | about 33 GB | **40-48 GB** | L40S 48 GB, RTX 6000 Ada 48 GB, A6000 48 GB, A100 80 GB |
| 16-bit | about 62 GB | 80 GB | A100 80 GB, H100 80 GB |

Expected time per review (one review at a time):

| Hardware | Thinking on (~2,700 out) | Thinking off (~700 out) |
|---|---|---|
| L4 24 GB, 4-bit | about 4-5 min | about 1 min |
| RTX 4090 / L40S, 4-bit | about 1-1.5 min | about 20-25 s |
| L40S 48 GB, 8-bit | about 2 min | about 35 s |
| A100 80 GB, 8-bit | about 1 min | about 15-20 s |
| **This server, CPU only, 4-bit** | **about 15-20 min** | **about 5-8 min** |

How these were worked out: generating text is limited by memory bandwidth (each new token reads all the weights
once): L4 300 GB/s, L40S 864 GB/s, RTX 4090 1 TB/s, A100 2 TB/s; this server's two sockets about 60-80 GB/s in
practice, so 2-4 tokens a second for a 19 GB model. Reading the 4,900-token prompt takes seconds on a GPU but
several minutes on these CPUs.

## Options to put to the hardware request

1. **One 48 GB GPU (L40S or RTX 6000 Ada)**: Gemma 4 31B at 8-bit with room for context, about 35 s a review with
   thinking off. Also fits gpt-oss-20b or a Qwen model for the agent brain.
2. **One 24 GB GPU (L4 / RTX 4090)**: Gemma 4 31B at 4-bit; quality may drop slightly at 4-bit, so it should be
   re-checked with the same 30-call judge before switching.
3. **No GPU, this server's CPU**: Gemma 4 31B is too slow (15-20 min a review). The smaller Gemma 4 26B-A4B (a
   mixture-of-experts model, about 4B parameters active per token) would be roughly 3-5× faster on CPU, perhaps 2-4
   min a review; it needs its own quality check, and it would compete with the other project's Ollama use.

Switching is one setting once a server exists: `RECORDINGS_LLM_CHAIN=openai:<model name>,groq` with
`LLM_SELFHOST_URL=http://<host>:11434/v1` (Ollama) or `http://<host>:8000/v1` (vLLM). See app/llm_chain.py.

A real CPU timing can be taken with the `gpt-oss:20b` already in Ollama (same kind of model as option 3) without
installing anything, but it would load the shared server for a few minutes: only with the user's OK.

## CPU timing on this server (17 Dec 2026, measured)

Ollama on the host (no network change), the models already installed, no GPU. Each model got the same 3 agent
turns, built exactly as the live agent sends them (the card-driven prompt: ~18,000-character system prompt with
every use-case card, the call state and the `agent_turn` tool), then one recording review (the app's review prompt
and tool, a real 24-line call, masked). Streamed, so time to first word is measured. Each model was unloaded right
after its last request. "First word" for gpt-oss is the whole answer: the tool call arrives in one piece at the end.

| Model | Request | Total | First word | Model load | Prompt tokens / time | Output tokens / time | Usable answer |
|---|---|---|---|---|---|---|---|
| qwen2.5:7b | turn 1 (cold) | 344 s | 337 s | 147 s | 7,672 / 188 s | 41 / 8 s | no: plain text, no tool call |
| qwen2.5:7b | turn 2 | 58 s | 53 s | 0 | 7,909 / 53 s | 26 / 5 s | no: plain text, asked a detail not on the card |
| qwen2.5:7b | turn 3 | 73 s | 58 s | 0 | 7,989 / 58 s | 78 / 15 s | no: plain text, off-topic question |
| qwen2.5:7b | review | 107 s | – | 0 | 4,090 / 87 s | 122 / 20 s | no: empty, no tool call |
| gpt-oss:20b | turn 1 (cold) | 561 s | 561 s | 430 s | 4,901 / 107 s | 128 / 23 s | tool call; asked a question but set action=create_ticket |
| gpt-oss:20b | turn 2 | 34 s | 34 s | 1 s | 5,076 / 9 s (prompt cache) | 135 / 24 s | tool call; invalid action "ask" |
| gpt-oss:20b | turn 3 | 30 s | 30 s | 0 | 5,120 / 9 s (prompt cache) | 133 / 21 s | tool call; asked for a UTR instead of closing |
| gpt-oss:20b | review | 93 s | 93 s | 0 | 1,998 / 40 s | 394 / 52 s | tool call, review and summary written |

Server load (1-minute average, 40 cores, other services running): 12.2 before qwen2.5:7b -> 37.8 after; 37.8 before
gpt-oss:20b -> 39.1 after (5-minute average up to 42). Load stayed around 32-40 for minutes after the models were
unloaded. Free memory was fine (43-46 GB available); the CPU is the limit: about 5-6 output tokens a second.

**Is CPU usable?**

- **(a) Live agent turns: no.** A warm gpt-oss:20b turn takes 30-34 s against the 2.5 s target, a cold one 9 min
  (7 min just to load); qwen2.5:7b does not return the structured answer at all. The answers were also weaker than
  the Claude/Groq brains (wrong action with a question, an invalid action value).
- **(b) Background reviews: only barely, and not on this shared server as it is.** gpt-oss:20b wrote a review of a
  short call in 93 s (warm); a typical longer call would take several minutes, so roughly 20-40 reviews an hour at
  best, after a 7-minute load. It pushes the shared server's load from ~12 to ~40, slowing the other services, and its
  review quality has not been checked against Gemma/Claude. qwen2.5:7b cannot do reviews (no tool call). A GPU (options
  1-2 above) is what makes self-hosting practical.
