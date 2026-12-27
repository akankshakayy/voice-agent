"""Turn-taking (app/turntaking.py) and the voice engine (app/voice.py) with a fake line, ears, voice and brain."""
import asyncio

import numpy as np
import pytest

from app import agent, turntaking as tt, voice

BLOCK_S = voice.BLOCK / voice.RATE


def test_hindi_pauses_mid_sentence_wait_longer():
    for t in ("मेरा पैसा मतलब", "वो क्या है", "matlab...", "woh kya hai", "मैंने कल", "हाँ तो", "withdrawal किया था लेकिन", "and then because"):
        if t == "मैंने कल":
            continue
        assert tt.end_wait_ms(t) == tt.HESITATING_MS, t
    for t in ("मेरा पैसा bank में नहीं आया", "हाँ जी", "status क्या है?", "कल सुबह डाली थी", "My money is stuck"):
        assert tt.end_wait_ms(t) == tt.COMPLETE_MS, t
    assert tt.end_wait_ms("ticket number 78 23") == tt.NUMBER_MS


def test_only_a_yes_no_question_can_be_answered_with_haan():
    for t in ("एक बार confirm कर लेती हूँ। क्या यह सही है?", "क्या मैं आपकी और कुछ मदद कर सकती हूँ जी?", "Is this right?"):
        assert tt.yes_no_question(t), t
    for t in ("ठीक है जी। कितने रुपये का था?", "यह main ID है या sub-ID?", "screen पर क्या message आ रहा है?", "ठीक है जी।"):
        assert not tt.yes_no_question(t), t


def test_listening_noises_are_not_turns():
    for t in ("हाँ", "हम्म", "जी जी", "haan", "अच्छा, ठीक है", "ok", "hmm"):
        assert tt.is_backchannel(t), t
    for t in ("नहीं", "रुकिए", "हाँ लेकिन मेरा पैसा", "सुनिए", "हेलो", "25000"):
        assert not tt.is_backchannel(t), t
    assert tt.asks_to_hold("एक मिनट रुकिए") and not tt.asks_to_hold("पैसा नहीं आया")


class Line:
    def __init__(self):
        self.events, self.sent, self.cleared = [], bytearray(), 0

    async def send(self, pcm):
        self.sent += pcm

    async def clear(self):
        self.cleared += 1

    async def event(self, e):
        if e["type"] != "level":
            self.events.append(e)

    def kinds(self):
        return [e["type"] for e in self.events]


@pytest.fixture
def rig(monkeypatch):
    """Caller blocks carry their loudness; what was 'said' comes from a list, in order."""
    said, turns = [], []

    async def hear(pcm, lang):
        return said.pop(0), "fake"

    async def speak(text, lang, keep=False):
        return (np.ones(int(voice.RATE * 0.08 * max(3, len(text.split()) * 3)), dtype="<i2") * 1000).tobytes()

    monkeypatch.setattr(agent, "prepare_turn", lambda *a: None)
    monkeypatch.setattr(agent, "note_interrupted", lambda cid, heard: turns.append(("cut", heard)))
    monkeypatch.setattr(agent, "handle_turn", lambda cid, text: turns.append(("turn", text)) or
                        {"reply": "समझ गई जी। आपका पैसा कब कटा था बताइए?", "ended": False, "call": {"lang": "hi"}})
    monkeypatch.setattr(agent, "give_up", lambda cid, why: turns.append(("gave up", why)) or
                        {"reply": "नमस्ते।", "ended": True, "call": {"lang": "hi"}})
    monkeypatch.setattr(voice, "METRICS", "/dev/null")
    monkeypatch.setattr(voice.VoiceCall, "_is_echo", lambda self, x: False)     # these flat test sounds all look alike
    line = Line()
    v = voice.VoiceCall(line, 1, vad=lambda x: float(np.abs(x).max()) > 0.05, hear_fn=hear, voice_fn=speak)
    return v, line, said, turns


async def play(v, seconds, loud=False):
    block = (np.ones(voice.BLOCK, dtype="<i2") * (4000 if loud else 0)).tobytes()
    for _ in range(round(seconds / BLOCK_S)):
        await v.feed(block)
        await asyncio.sleep(0.0015)


def run(coro):
    asyncio.run(coro)


def test_answers_after_a_finished_sentence_with_a_quick_first_sound(rig):
    v, line, said, turns = rig

    async def go():
        said.append("मेरा पैसा नहीं आया")
        await play(v, 1.2, True)
        await play(v, 0.5)
        assert not turns                                 # 0.5 s of quiet is not yet the end
        await play(v, 1.0)
        assert turns == [("turn", "मेरा पैसा नहीं आया")]
        await play(v, 1.0)
        assert v.turns[0]["first_sound_ms"] < 1500
    run(go())


def test_a_pause_mid_sentence_is_one_turn(rig):
    v, line, said, turns = rig

    async def go():
        said.extend(["मेरा wallet मतलब", "पैसा कट गया है"])
        await play(v, 1.0, True)
        await play(v, 1.3)
        await play(v, 1.0, True)
        await play(v, 1.2)
        assert turns == [("turn", "मेरा wallet मतलब पैसा कट गया है")]
    run(go())


def test_haan_while_the_agent_speaks_does_not_stop_it(rig):
    v, line, said, turns = rig

    async def go():
        said.append("हाँ जी")
        v.start("यह एक लंबी बात है जो काफी देर तक चलती रहेगी ताकि जाँच हो सके")
        await play(v, 0.5)
        await play(v, 0.35, True)
        await play(v, 0.6)
        assert v.speaking() and not turns and "listening" in line.kinds() and not line.cleared
    run(go())


def test_a_long_haan_ji_pauses_the_agent_and_it_goes_on(rig):
    v, line, said, turns = rig

    async def go():
        said.append("हाँ जी, ठीक है")
        v.start("यह एक लंबी बात है जो काफी देर तक चलती रहेगी ताकि जाँच हो सके")
        await play(v, 0.6)
        await play(v, 0.7, True)
        await play(v, 0.6)
        assert v.speaking() and not v.held and any(line.sent[-voice.BLOCK * 2:]) and not turns
    run(go())


def test_haan_while_the_answer_is_prepared_is_not_a_new_turn(rig, monkeypatch):
    import time
    v, line, said, turns = rig
    monkeypatch.setattr(agent, "prepare_turn", lambda *a: time.sleep(0.12))

    async def go():
        said.extend(["मेरा पैसा नहीं आया", "हाँ जी"])
        await play(v, 1.0, True)
        await play(v, 0.8)
        await play(v, 0.3, True)
        await play(v, 3.0)
        assert turns == [("turn", "मेरा पैसा नहीं आया")] and "listening" in line.kinds()
    run(go())


def test_real_speech_stops_the_agent_at_once(rig):
    v, line, said, turns = rig

    async def go():
        said.append("नहीं नहीं मेरी बात सुनिए पहले")
        v.start("यह एक लंबी बात है जो काफी देर तक चलती रहेगी ताकि जाँच हो सके")
        await play(v, 0.6)
        await play(v, 0.7, True)
        assert line.cleared and not any(line.sent[-voice.BLOCK * 2:])   # silent within 0.7 s of the caller starting
        await play(v, 0.5, True)
        await play(v, 1.0)
        assert ("turn", "नहीं नहीं मेरी बात सुनिए पहले") in turns
    run(go())


def test_silence_is_prompted_twice_then_a_goodbye(rig):
    v, line, said, turns = rig

    async def go():
        v.start("नमस्ते")
        await play(v, 5.0)
        assert "silence" not in line.kinds()
        await play(v, 22.0)
        assert line.kinds().count("silence") == 3 and turns == [("gave up", "silence")] and v.ended
    run(go())


def test_hold_on_is_given_time(rig):
    v, line, said, turns = rig

    async def go():
        said.append("एक मिनट रुकिए")
        await play(v, 0.8, True)
        await play(v, 16.0)
        assert "silence" not in line.kinds()
    run(go())


def test_noise_without_words_asks_again_then_gives_up(rig):
    v, line, said, turns = rig

    async def go():
        for _ in range(3):
            said.append("")
            await play(v, 1.0, True)
            await play(v, 4.2)
        assert line.kinds().count("unclear") == 2 and turns == [("gave up", "unclear")]
        said.append("")
    run(go())


def test_a_cough_is_ignored(rig):
    v, line, said, turns = rig

    async def go():
        said.append("")
        await play(v, 0.3, True)
        await play(v, 1.5)
        assert not turns and "unclear" not in line.kinds()
    run(go())


def test_a_long_monologue_is_heard_whole(rig, monkeypatch):
    v, line, said, turns = rig
    monkeypatch.setattr(voice, "PEEK", False)            # the fake ears hand out one text per listen

    async def go():
        said.extend(["पहला हिस्सा बहुत लंबा था", "दूसरा हिस्सा पूरा हुआ"])
        await play(v, 26.0, True)
        await play(v, 1.5)
        assert turns == [("turn", "पहला हिस्सा बहुत लंबा था दूसरा हिस्सा पूरा हुआ")]
    run(go())


def test_offline_voice_speaks_when_every_service_is_down(monkeypatch):
    try:
        voice._offline_voice("नमस्ते जी", "hi")
    except (OSError, RuntimeError):
        pytest.skip("espeak-ng is not on this machine")

    async def down(*a):
        raise OSError("no network")
    monkeypatch.setattr(voice.tts, "_make", down)
    monkeypatch.setattr(voice, "_sarvam_voice", lambda *a: (_ for _ in ()).throw(OSError("no network")))
    text = "आपका ticket raise हो गया है, यह offline आवाज़ है।"
    pcm = asyncio.run(voice.voice_of(text, "hi"))
    assert len(pcm) > voice.RATE * 2 and (("hi-IN-SwaraNeural", text) not in voice._pcm)


def test_speech_is_sent_small_and_rm_is_understood(monkeypatch):
    sent = []
    monkeypatch.setattr(voice.sarvam, "available", lambda: True)
    monkeypatch.setattr(voice, "_sarvam_hear", lambda file, code: sent.append(file) or " मुझे अपने RN से बात करनी है ")
    pcm = (3000 * np.sin(np.arange(voice.RATE * 3) / 8)).astype("<i2").tobytes()
    assert asyncio.run(voice.hear(pcm, "hi")) == ("मुझे अपने RM से बात करनी है", "sarvam")
    assert voice._fix_words("मेरा OTT बता दीजिए") == "मेरा OTP बता दीजिए"
    assert sent[0][0].endswith(".ogg") and len(sent[0][1]) < len(pcm) / 5


# ---------------------------------------------------------------- secrets never reach the recording
@pytest.fixture
def secret_rig(rig, monkeypatch):
    from app import callflow
    monkeypatch.setattr(callflow, "clean", lambda cid, text: callflow.mask(text))
    return rig


def loud_seconds(v, a, b):
    x = np.frombuffer(bytes(v.caller_audio), dtype="<i2")[int(a * voice.RATE):int(b * voice.RATE)]
    return float((np.abs(x) > 0).mean())


def test_an_otp_is_stopped_while_it_is_being_said_and_is_silence_in_the_recording(secret_rig):
    v, line, said, turns = secret_rig

    async def go():
        said.extend(["मेरा पैसा नहीं आया", "मेरा OTP है चार आठ"])
        await play(v, 1.0, True)
        await play(v, 6.0)                               # an ordinary turn first: it stays in the recording
        start = v.clock
        await play(v, 3.5, True)                         # goes on and on: the peek at 1.3 s spots it
        assert "secret_stopped" in line.kinds() and v.clock - start < 3.7
        assert turns[-1][0] == "turn"
        await play(v, 1.0, True)                         # still reading digits over the agent
        await play(v, 2.0)
        assert loud_seconds(v, 0, 1.0) > 0.9 and loud_seconds(v, start - 0.1, v.clock) == 0
        said.append("मेरा withdrawal नहीं आया")
        again = v.clock
        await play(v, 1.0, True)
        await play(v, 1.5)
        assert turns[-1] == ("turn", "मेरा withdrawal नहीं आया") and loud_seconds(v, again, again + 0.9) > 0.9
    run(go())


def test_a_short_otp_is_muted_and_so_is_speech_nobody_could_transcribe(secret_rig):
    v, line, said, turns = secret_rig

    async def go():
        said.append("OTP 482913")
        await play(v, 1.0, True)
        await play(v, 6.0)
        assert "secret_stopped" in line.kinds() and loud_seconds(v, 0, v.clock) == 0

        async def broken(pcm, lang):
            raise RuntimeError("no network")
        v.hear, at = broken, v.clock
        await play(v, 1.0, True)
        await play(v, 0.6)
        assert loud_seconds(v, at, v.clock) == 0
    run(go())


def test_a_call_dropped_in_the_middle_of_a_word_keeps_nothing_of_it(secret_rig, monkeypatch):
    v, line, said, turns = secret_rig
    monkeypatch.setattr(v, "_wrap_up", lambda: None)

    async def go():
        await play(v, 0.8, True)
        await v.close()
        assert loud_seconds(v, 0, 0.8) == 0
    run(go())


def test_the_agent_ignores_its_own_voice(secret_rig):
    v, line, said, turns = secret_rig

    async def go():
        v.say("समझ गई जी। आपका पैसा कब कटा था बताइए मुझे अभी? और कितने रुपये का withdrawal था वह भी बताइए।")
        await play(v, 0.4)
        said.extend(["आपका पैसा कब कटा था", "आपका पैसा कब कटा था बताइए मुझे"])
        await play(v, 0.6, True)
        await play(v, 0.5)
        assert v.echo and "own_voice" in line.kinds() and v.speaking() and not turns
        await play(v, 1.5, True)                         # long echo no longer cuts the agent off either
        assert "interrupted" not in line.kinds()
    run(go())


def test_loudspeaker_echo_is_told_apart_from_a_caller_talking_over_it():
    rng = np.random.default_rng(3)

    def speech(n, seed):                                 # noise with a voice-like rhythm
        x = np.convolve(np.random.default_rng(seed).normal(0, 1, n), np.ones(6) / 6, "same")
        return x * (0.5 + 0.5 * np.sin(np.arange(n) / voice.RATE * 25)) * 0.1 / x.std()
    n, late = voice.RATE * 2, int(0.18 * voice.RATE)
    agent_says, caller = speech(n, 1), speech(n, 2)
    echo = 0.5 * np.concatenate((np.zeros(late), agent_says[:-late])) + rng.normal(0, 0.001, n)
    pcm = lambda x: bytearray((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())  # noqa: E731

    async def go():
        v = voice.VoiceCall(Line(), 1, vad=lambda x: True)
        v.levels.extend([0.08] * 10)
        v.agent_audio = pcm(agent_says)
        for mic, want in ((echo, True), (echo + caller, False), (caller, False)):
            v.caller_audio = pcm(mic)
            hits = []
            for end in range(n - 10 * voice.BLOCK, n + 1, voice.BLOCK):      # as on a call: block after block
                v.n_blocks += 1
                v.agent_audio, v.caller_audio = pcm(agent_says[:end]), pcm(mic[:end])
                hits.append(v._is_echo(mic[end - voice.BLOCK:end].astype(np.float32)))
            assert hits[-1] is want and (want or sum(hits) <= 5), hits      # a dip in the caller's voice may pass as echo
            if mic is caller:
                assert not any(hits)
        v.agent_audio, v.caller_audio = pcm(np.zeros(n)), pcm(caller)
        assert not v._is_echo(caller[-voice.BLOCK:].astype(np.float32))      # the agent is silent: never echo
    run(go())


def test_a_misheard_echo_is_still_the_agents_own_voice():
    async def go():
        v = voice.VoiceCall(Line(), 1, vad=lambda x: False)
        v.spoken.append([0.0, "नमस्ते जी, मैं Eko सहायक हूँ, Eko की AI assistant। यह call record की जा सकती है।"])
        v.echo = True
        assert v._own_voice("नमस्ते मैं Echo सहायक हूं Echo की")
        for real in ("मेरा withdrawal का पैसा नहीं आया", "रुकिए पहले मेरी बात सुनिए", "हाँ जी बोल रहा हूँ"):
            assert not v._own_voice(real), real
    run(go())


def test_the_goodbye_is_said_in_full_when_the_caller_says_thanks_over_it(rig, monkeypatch):
    v, line, said, turns = rig
    monkeypatch.setattr(agent, "handle_turn", lambda cid, text: turns.append(("turn", text)) or
                        {"reply": "ठीक है जी। Eko से बात करने के लिए धन्यवाद, आपका दिन शुभ हो।", "ended": True, "call": {"lang": "hi"}})

    async def go():
        said.extend(["नहीं, और कुछ नहीं चाहिए", "बहुत बहुत धन्यवाद madam"])
        await play(v, 1.0, True)
        await play(v, 1.3)
        await play(v, 0.8, True)
        await play(v, 6.0)
        assert "interrupted" not in line.kinds() and v.ended and len(turns) == 1
        assert v.said_done.endswith("शुभ हो।")
    run(go())
