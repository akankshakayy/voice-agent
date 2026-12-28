"""Everything the agent says outside the LLM, in Hindi and English, plus language detection.

Hindi is written in Devanagari so the Hindi TTS voice pronounces it naturally (Roman-script
Hinglish gets read with English phonetics). Banking / app terms stay in Latin script
(DMT, transaction ID, UTR, OTP) because that is how CSPs actually say them.

A call's language is "ask" (caller hasn't chosen yet), "hi" or "en".
"""
import re

LANGS = ("hi", "en")
DEFAULT = "hi"

PHRASES = {
    # Bilingual opener when the caller picks the language
    "choose_lang": {
        "hi": "नमस्ते! Eko सहायक में आपका स्वागत है। हिंदी में बात करने के लिए 'हिंदी' बोलिए। "
              "For English, please say 'English'.",
    },
    "greet_unknown": {
        "hi": "नमस्ते, मैं Eko सहायक हूँ, Eko की AI assistant। यह call record की जा रही है। कृपया अपना CSP ID बताइए, जैसे C S P 1 0 2 3 1।",
        "en": "Hello, I am Eko Sahayak, Eko's AI assistant. This call is being recorded. Please tell me your CSP ID, for example C S P 1 0 2 3 1.",
    },
    "greet_inbound": {
        "hi": "नमस्ते {name} जी, मैं Eko सहायक हूँ, Eko की AI assistant, {rm} जी की तरफ़ से। यह call record की जा रही है। बताइए, आज मैं आपकी क्या मदद कर सकती हूँ?",
        "en": "Hello {name} ji, I am Eko Sahayak, Eko's AI assistant, on behalf of {rm}. This call is being recorded. How can I help you today?",
    },
    "greet_outbound": {
        "hi": "नमस्ते {name} जी, मैं Eko सहायक, Eko की AI assistant, {rm} जी की तरफ़ से बोल रही हूँ। यह call record की जा रही है।",
        "en": "Hello {name} ji, this is Eko Sahayak, Eko's AI assistant, calling on behalf of {rm}. This call is being recorded.",
    },
    "outbound_support_q": {
        "hi": "क्या आपको Eko की किसी service में कोई दिक्कत आ रही है?",
        "en": "Are you facing any problem with an Eko service?",
    },
    "slab_pushback": {
        "hi": "समझ सकती हूँ जी। जो scheme आसान हो, जैसे PMSBY या APY, उससे शुरू कर सकते हैं। आप कितने और किस तारीख तक कर पाएँगे?",
        "en": "I understand. You could start with the easier schemes, like PMSBY or APY. How many can you do, and by which date?",
    },
    "docs_pushback": {
        "hi": "समझ सकती हूँ जी। बताइए, यह document आप किस तारीख तक भेज पाएँगे?",
        "en": "I understand. By which date will you be able to send the document?",
    },
    "noted_commitment": {
        "hi": "ठीक है जी, मैंने नोट कर लिया है और {rm} जी को बता दूँगी। धन्यवाद!",
        "en": "Thank you, I have noted that and will let {rm} know. Thank you!",
    },
    "your_rm": {"hi": "आपके RM", "en": "your RM"},
    "rm_team": {"hi": "RM", "en": "the RM"},
    "lang_switched": {
        "hi": "ठीक है, अब हम हिंदी में बात करेंगे। बताइए, मैं आपकी क्या मदद कर सकती हूँ?",
        "en": "Sure, let's continue in English. Please go ahead.",
    },
    "identified": {
        "hi": "धन्यवाद {name} जी, आपकी पहचान हो गई। बताइए क्या समस्या है?",
        "en": "Thank you {name} ji, I have found your account. Please tell me the problem.",
    },
    "human_escalate": {
        "hi": "बिल्कुल, मैं आपकी बात आपके RM तक पहुँचा रही हूँ। वे आपसे बात करेंगे।",
        "en": "Of course, I am passing this to your RM. They will get back to you.",
    },
    "angry_escalate": {
        "hi": "माफ़ कीजिए, आपको इतनी परेशानी हुई। मैं यह call अभी आपके RM को दे रही हूँ, वे आपसे बात करेंगे।",
        "en": "I am sorry for the trouble you have had. I am handing this to your RM right now, they will speak with you.",
    },
    "max_turns": {
        "hi": "मैं यह call आपके RM को forward कर रही हूँ, वे आपसे बात करेंगे।",
        "en": "I am forwarding this call to your RM, they will speak with you.",
    },
    "not_understood_final": {
        "hi": "माफ़ कीजिए, मुझे आपकी बात ठीक से समझ नहीं आ रही। मैं आपके RM को बता रही हूँ, वे आपको call back करेंगे।",
        "en": "Sorry, I am not able to understand you clearly. I am informing your RM, they will call you back.",
    },
    "not_understood_retry": {
        "hi": "माफ़ कीजिए, आवाज़ साफ़ नहीं आई। क्या आप एक बार फिर से बता सकते हैं?",
        "en": "Sorry, I couldn't hear that clearly. Could you please say it again?",
    },
    "ticket_raised": {
        "hi": "आपका ticket raise हो गया है, number {no}। {rm} जी की team इसे देखेगी। धन्यवाद!",
        "en": "Your ticket has been raised, number {no}. {rm}'s team will look into it. Thank you!",
    },
    "reference": {"hi": "Reference number {no}।", "en": "Reference number {no}."},
    "escalated": {"hi": "मैंने आपकी बात {rm} जी तक पहुँचा दी है, वे आपसे बात करेंगे। Reference number {no}। धन्यवाद!",
                  "en": "I have passed this to {rm}, who will get back to you. Reference number {no}. Thank you!"},
    "off_tree_ask": {"hi": "अच्छा जी। थोड़ा और बताइए, यह किस चीज़ के बारे में है?",
                     "en": "I see. Could you tell me a little more about what this is regarding?"},
    "off_tree": {"hi": "समझ गई जी। मैंने आपकी बात आपके शब्दों में नोट कर ली है, आपके RM इसे देखेंगे।",
                 "en": "I see. I have noted this in your words, and your RM will look into it."},
    "ack_sorry": {"hi": "परेशानी के लिए माफ़ी चाहती हूँ जी।", "en": "I am sorry for the trouble."},
    "ack_ok": {"hi": "ठीक है जी।", "en": "Okay."},
    "noted_close": {"hi": "ठीक है जी, मैंने सब नोट कर लिया है।", "en": "Okay, I have noted everything."},
    "ticket_noted": {"hi": "इसका ticket number {no} है।", "en": "The ticket number for this is {no}."},
    "next_topic": {"hi": "अब आपकी दूसरी बात, {topic}।", "en": "Now your other point, {topic}."},
    "bye": {"hi": "धन्यवाद! आपका दिन शुभ हो।", "en": "Thank you! Have a good day."},
    "no_tickets": {
        "hi": "आपके नाम पर अभी कोई complaint दर्ज नहीं है। अगर कोई नई समस्या है तो बताइए।",
        "en": "There is no complaint registered in your name right now. Please tell me if you have a new problem.",
    },
    "ticket_not_found": {
        "hi": "यह number मुझे आपके records में नहीं मिला। मैंने इसे RM के लिए follow-up में नोट कर दिया है। धन्यवाद!",
        "en": "I could not find this number in your records. I have noted it for the RM to follow up. Thank you!",
    },
    "ticket_status": {
        "hi": "आपका {cat} वाला ticket, number {no}, {st}। धन्यवाद!",
        "en": "Your {cat} ticket, number {no}, {st}. Thank you!",
    },
    "st_open": {"hi": "अभी खुला है और team इसे देख रही है", "en": "is open and the team is looking into it"},
    "st_in_progress": {"hi": "पर काम चल रहा है", "en": "is being worked on"},
    "st_resolved": {"hi": "resolve हो चुका है", "en": "has been resolved"},
    "st_closed": {"hi": "बंद हो चुका है", "en": "has been closed"},
    # Rules engine
    "confirm_declined": {
        "hi": "ठीक है, मैं आपके RM को यह call forward कर रही हूँ, वे आपसे संपर्क करेंगे।",
        "en": "Alright, I am forwarding this call to your RM, they will contact you.",
    },
    "unclear_intent": {
        "hi": "माफ़ कीजिए, मैं समझ नहीं पाई। क्या आपकी समस्या money transfer, AePS, wallet, commission, bill payment या app से जुड़ी है?",
        "en": "Sorry, I didn't understand. Is your problem about money transfer, AePS, wallet, commission, bill payment or the app?",
    },
    "fraud": {
        "hi": "यह गंभीर मामला है। मैं इसे तुरंत आपके RM को urgent priority पर भेज रही हूँ। कृपया किसी के साथ OTP या PIN share न करें।",
        "en": "This is a serious matter. I am sending it to your RM right away on urgent priority. Please do not share your OTP or PIN with anyone.",
    },
    "understood_prefix": {"hi": "समझ गई, {spoken} की समस्या है। ", "en": "I understand, this is a {spoken} problem. "},
    "confirm": {
        "hi": "मैं confirm कर लेती हूँ - {spoken} की समस्या। {details}। क्या मैं ticket raise कर दूँ?",
        "en": "Let me confirm - a {spoken} problem. {details}. Shall I raise a ticket?",
    },
    # ---- full call flow (app/callflow.py)
    "flow_greet": {
        "hi": "नमस्ते जी, मैं Eko सहायक हूँ, Eko की AI assistant। यह call record की जा सकती है। क्या मेरी बात {name} जी से हो रही है?",
        "en": "Hello, I am Eko Sahayak, Eko's AI assistant. This call may be recorded. Am I speaking with {name} ji?"},
    "flow_greet_unknown": {
        "hi": "नमस्ते जी, मैं Eko सहायक हूँ, Eko की AI assistant। यह call record की जा सकती है। कृपया अपना CSP ID बताइए।",
        "en": "Hello, I am Eko Sahayak, Eko's AI assistant. This call may be recorded. Please tell me your CSP ID."},
    "how_help": {"hi": "धन्यवाद {name} जी। बताइए, मैं आपकी क्या मदद कर सकती हूँ?",
                 "en": "Thank you {name} ji. How can I help you today?"},
    "thanks_name": {"hi": "धन्यवाद {name} जी।", "en": "Thank you {name} ji."},
    "wrong_person_in": {"hi": "माफ़ कीजिए जी। कृपया अपना CSP ID बताइए, ताकि मैं सही record देख सकूँ।",
                        "en": "I am sorry. Please tell me your CSP ID so that I can open the right record."},
    "wrong_person_out": {"hi": "माफ़ कीजिए जी, आपको परेशानी हुई। मैंने नोट कर लिया है, हम number check कर लेंगे। धन्यवाद, आपका दिन शुभ हो।",
                         "en": "I am sorry to have troubled you. I have noted it and we will check the number. Thank you, have a good day."},
    "person_away": {"hi": "कोई बात नहीं जी। मैंने नोट कर लिया है, हम उन्हें बाद में call करेंगे। धन्यवाद, आपका दिन शुभ हो।",
                    "en": "No problem. I have noted it and we will call them later. Thank you, have a good day."},
    "ask_callback_time": {"hi": "कोई बात नहीं जी। आपको किस समय call करना ठीक रहेगा?",
                          "en": "No problem. What would be a good time to call you?"},
    "callback_noted": {"hi": "ठीक है जी, मैंने callback के लिए {when} नोट कर लिया है। धन्यवाद, आपका दिन शुभ हो।",
                       "en": "Alright, I have noted {when} for the callback. Thank you, have a good day."},
    "callback_noted_no_time": {"hi": "ठीक है जी, मैंने callback नोट कर लिया है। धन्यवाद, आपका दिन शुभ हो।",
                               "en": "Alright, I have noted a callback. Thank you, have a good day."},
    "robot": {"hi": "जी, मैं इंसान नहीं हूँ, मैं Eko की AI assistant हूँ। आप चाहें तो मैं आपकी बात आपके RM तक पहुँचा सकती हूँ।",
              "en": "I am not a person, I am Eko's AI assistant. If you prefer, I can pass your message to your RM."},
    "secret": {"hi": "कृपया OTP share न करें जी। OTP, PIN, password, आधार या bank details किसी को मत बताइए, Eko यह call पर कभी नहीं माँगता।",
               "en": "Please do not share your OTP. Never tell anyone an OTP, PIN, password, Aadhaar or bank details, Eko never asks for these on a call."},
    "secret_ask": {"hi": "माफ़ कीजिए जी, OTP, PIN या password मैं न दे सकती हूँ, न ले सकती हूँ। Eko यह call पर कभी नहीं माँगता।",
                   "en": "I am sorry, I can neither give nor take an OTP, PIN or password. Eko never asks for these on a call."},
    "go_on": {"hi": "जी, आगे बताइए।", "en": "Please go on."},
    "calm": {"hi": "माफ़ कीजिए जी, आपको इतनी परेशानी हुई, मैं समझ सकती हूँ। क्या मैं आपकी बात आपके RM तक पहुँचा दूँ, या आप मुझे समस्या बताना चाहेंगे?",
             "en": "I am sorry for the trouble, I understand. Shall I pass this to your RM, or would you like to tell me the problem?"},
    "rm_note": {"hi": "ज़रूर जी। मैं {rm} जी को क्या बताऊँ, किस बारे में बात करनी है?",
                "en": "Of course. What should I tell {rm}, what is it about?"},
    "rm_noted": {"hi": "मैंने आपकी बात नोट कर ली है, {rm} जी आपको call back करेंगे। Reference number {no}।",
                 "en": "I have noted your message, {rm} will call you back. The reference number is {no}."},
    "angry_noted": {"hi": "माफ़ कीजिए जी, आपको परेशानी हुई। मैंने आपकी बात {rm} जी तक पहुँचा दी है, वे आपको call back करेंगे। Reference number {no}।",
                    "en": "I am sorry for the trouble. I have passed this to {rm}, who will call you back. The reference number is {no}."},
    "readback": {"hi": "एक बार confirm कर लेती हूँ। {details}। क्या यह सही है?", "en": "Let me confirm. {details}. Is that right?"},
    "what_to_correct": {"hi": "माफ़ कीजिए जी। इसमें क्या सही करना है?", "en": "I am sorry. What should I correct?"},
    "anything_else": {"hi": "क्या मैं आपकी और कुछ मदद कर सकती हूँ, {hon}?", "en": "Is there anything else I can help you with, {hon}?"},
    "other_topic": {"hi": "आपने {topic} के बारे में भी पूछा था। क्या अब उस पर बात करें?",
                    "en": "You also asked about {topic}. Shall we take that up now?"},
    "tell_me": {"hi": "जी, बताइए।", "en": "Yes, please tell me."},
    "raised": {"hi": "आपका ticket raise हो गया है। Ticket number {no} है। {rm} जी की team इसे देखकर आपको call back करेगी।",
               "en": "Your ticket has been raised. The number is {no}. {rm}'s team will look into it and call you back."},
    "still_ticket": {"hi": "यह बात आपके ticket number {no} में नोट कर ली है। इसका सही जवाब {rm} जी की team जाँच करके call पर देगी।",
                     "en": "I have added this to your ticket number {no}. {rm}'s team will check and give you the right answer on the call."},
    "still_urgent": {"hi": "मैं समझ रही हूँ जी। इसका पक्का जवाब मेरे पास नहीं है, इसलिए मैंने लिख दिया है कि {rm} जी की team आपको जल्दी call करे। इसके अलावा कोई और काम है जी?",
                     "en": "I understand. I do not have a sure answer to this, so I have written that {rm}'s team should call you soon. Is there anything besides this?"},
    "still_close": {"hi": "जी, आपकी पूरी बात नोट है और {rm} जी की team आपको जल्दी call करेगी। Eko से बात करने के लिए धन्यवाद, नमस्ते।",
                    "en": "Everything you said is noted and {rm}'s team will call you soon. Thank you for speaking with Eko, goodbye."},
    "still_noted": {"hi": "जी, यह भी नोट कर लिया है। इसकी जानकारी {rm} जी देंगे।", "en": "Noted. {rm} will tell you about this."},
    "unknown_logged": {"hi": "इसकी सही जानकारी अभी मेरे पास नहीं है। मैंने आपका सवाल नोट कर लिया है, {rm} जी आपको call back करके बताएँगे। Reference number {no}।",
                       "en": "I do not have the right answer to this. I have noted your question, and {rm} will call you back about it. The reference number is {no}."},
    "outside": {"hi": "यह मैंने नोट कर लिया है, {rm} जी आपको call back करके बताएँगे।", "en": "I have noted this, {rm} will call you back about it."},
    "date_gone": {"hi": "माफ़ कीजिए जी, तारीख साफ़ नहीं सुनाई दी।", "en": "Sorry, I did not catch the date."},
    "when_done": {"hi": "समय मैं पक्का नहीं बता सकती जी, RM की team आपको call करके बता देगी।", "en": "I cannot promise a time; the RM's team will call and tell you."},
    "sorry_repeat": {"hi": "बार-बार पूछने के लिए माफ़ी चाहती हूँ जी।", "en": "I am sorry for asking again."},
    "side_topic": {"hi": "समझ सकती हूँ। {topic} वाली बात मैंने नोट कर ली है, {rm} जी आपको call back करके बताएँगे।",
                   "en": "I understand. I have noted the point about {topic}, {rm} will call you back about it."},
    "side_again": {"hi": "{topic} की सही जानकारी {rm} जी ही देंगे, मैं उन्हें ज़रूर बता दूँगी।", "en": "{rm} will give you the right answer about {topic}, I will make sure to tell them."},
    "readback_short": {"hi": "{details}, क्या यह सही है?", "en": "{details}, is that right?"},
    "thanks_short": {"hi": "धन्यवाद।", "en": "Thank you."},
    "close_short": {"hi": "ठीक है, {rm} जी को मैं बता दूँगी। Eko से बात करने के लिए धन्यवाद, आपका दिन शुभ हो।", "en": "Alright, I will tell {rm}. Thank you for speaking with Eko, have a good day."},
    "repeat": {"hi": "मैं दोबारा बताती हूँ।", "en": "Let me say that again."},
    "who_am_i": {"hi": "मैं Eko की AI assistant हूँ, {rm} जी की तरफ़ से call कर रही हूँ। क्या मेरी बात {name} जी से हो रही है?",
                 "en": "I am Eko's AI assistant, calling on behalf of {rm}. Am I speaking with {name}?"},
    "person_again": {"hi": "नमस्ते। क्या मेरी बात {name} जी से हो रही है?", "en": "Hello. Am I speaking with {name}?"},
    "not_clear": {"hi": "माफ़ कीजिए, आवाज़ साफ़ नहीं आई।", "en": "Sorry, I could not hear you clearly."},
    "say_again": {"hi": "माफ़ कीजिए जी, एक बार फिर बताइए।", "en": "Sorry, please tell me once more."},
    "noted_short": {"hi": "ठीक है जी, मैंने नोट कर लिया है।", "en": "Okay, I have noted it."},
    "other_topic_out": {"hi": "अब {topic} वाली बात भी पूरी कर लें?", "en": "Shall we also finish the point about {topic}?"},
    "close_ticket": {"hi": "ठीक है जी। {rm} जी की team आपका मामला देखकर आपको call back करेगी। Eko से बात करने के लिए धन्यवाद, आपका दिन शुभ हो।",
                     "en": "Alright. {rm}'s team will look into your case and call you back. Thank you for speaking with Eko, have a good day."},
    "close_noted": {"hi": "ठीक है जी। मैंने आपकी बात नोट कर ली है और {rm} जी को बता दूँगी। Eko से बात करने के लिए धन्यवाद, आपका दिन शुभ हो।",
                    "en": "Alright. I have noted what you said and will tell {rm}. Thank you for speaking with Eko, have a good day."},
    "close_plain": {"hi": "ठीक है जी। Eko से बात करने के लिए धन्यवाद, आपका दिन शुभ हो।",
                    "en": "Alright. Thank you for speaking with Eko, have a good day."},
    "can_you_hear": {"hi": "हेलो, क्या आप मुझे सुन पा रहे हैं?", "en": "Hello, can you hear me?"},
    "can_you_hear_2": {"hi": "हेलो जी, आपकी आवाज़ नहीं आ रही है। क्या आप line पर हैं?",
                       "en": "Hello, I cannot hear you. Are you still on the line?"},
    "silence_bye": {"hi": "लगता है आवाज़ नहीं आ रही है। मैंने नोट कर लिया है, हम आपको बाद में call करेंगे। धन्यवाद, नमस्ते।",
                    "en": "It seems I cannot hear you. I have noted it and we will call you later. Thank you, goodbye."},
    "unclear_bye": {"hi": "माफ़ कीजिए जी, आवाज़ साफ़ नहीं आ रही है। मैंने {rm} जी के लिए नोट कर दिया है, वे आपको call back करेंगे। धन्यवाद, नमस्ते।",
                    "en": "I am sorry, the line is not clear. I have left a note for {rm}, who will call you back. Thank you, goodbye."},
}

SLOT_QUESTIONS = {
    "hi": {
        "txn_id": "कृपया transaction ID बताइए।",
        "amount": "कितने रुपये का transaction था?",
        "txn_date": "यह transaction किस दिन हुआ था?",
        "bank_name": "Customer का bank कौन सा है?",
        "utr_or_ref": "Payment का UTR या reference number बताइए।",
        "payment_mode": "पैसा किस तरीके से भेजा था - UPI, NEFT या cash deposit?",
        "month": "किस महीने का commission नहीं आया?",
        "product": "किस service का commission - DMT, AePS या bill payment?",
        "issue_detail": "थोड़ा detail में बताइए, समस्या क्या है?",
        "device_or_screen": "समस्या app में है या biometric device में?",
        "error_message": "Screen पर कोई error message आ रहा है? क्या लिखा है?",
        "biller": "किस biller या operator का payment था?",
        "request_time": "Withdrawal की request किस समय डाली थी?",
        "wallet_debited": "क्या amount आपके wallet से debit हो गया है?",
    },
    "en": {
        "txn_id": "Please tell me the transaction ID.",
        "amount": "What was the transaction amount in rupees?",
        "txn_date": "On which day did this transaction happen?",
        "bank_name": "Which bank does the customer have?",
        "utr_or_ref": "Please tell me the UTR or reference number of the payment.",
        "payment_mode": "How was the money sent - UPI, NEFT or cash deposit?",
        "month": "For which month was the commission not received?",
        "product": "Commission for which service - DMT, AePS or bill payment?",
        "issue_detail": "Please describe the problem in a little more detail.",
        "device_or_screen": "Is the problem in the app or the biometric device?",
        "error_message": "Is any error message showing on the screen? What does it say?",
        "biller": "Which biller or operator was the payment for?",
        "request_time": "At what time did you place the withdrawal request?",
        "wallet_debited": "Has the amount already been debited from your wallet?",
    },
}

# How each category is named in a spoken sentence
SPOKEN = {
    "dmt_failed": {"hi": "money transfer", "en": "money transfer"},
    "aeps_issue": {"hi": "AePS", "en": "AePS"},
    "wallet_topup": {"hi": "wallet load", "en": "wallet load"},
    "wallet_withdrawal": {"hi": "wallet withdrawal", "en": "wallet withdrawal"},
    "commission": {"hi": "commission", "en": "commission"},
    "kyc_onboarding": {"hi": "KYC", "en": "KYC"},
    "app_device": {"hi": "app या device", "en": "app or device"},
    "bbps_recharge": {"hi": "bill payment", "en": "bill payment"},
    "refund_status": {"hi": "refund", "en": "refund"},
    "fraud_report": {"hi": "fraud", "en": "fraud"},
    "ticket_status": {"hi": "complaint status", "en": "complaint status"},
    "general_query": {"hi": "general", "en": "general"},
    "slab_target": {"hi": "slab target", "en": "slab target"},
    "pending_documents": {"hi": "pending document", "en": "pending document"},
}


def norm(lang: str | None) -> str:
    return lang if lang in LANGS else DEFAULT


def t(key: str, lang: str | None, **kw) -> str:
    variants = PHRASES[key]
    text = variants.get(norm(lang)) or variants[DEFAULT]
    return text.format(**kw) if kw else text


def slot_question(slot: str, lang: str | None) -> str:
    return SLOT_QUESTIONS[norm(lang)][slot]


def spoken(cat: str, fallback: str, lang: str | None) -> str:
    return SPOKEN.get(cat, {}).get(norm(lang), fallback)


# ---------------------------------------------------------------- language detection
_EN_WORDS = {"english", "inglish", "angrezi", "angreji", "इंग्लिश", "अंग्रेज़ी", "अंग्रेजी", "انگریزی", "انگلش"}
_HI_WORDS = {"hindi", "हिंदी", "हिन्दी", "ہندی"}
_SWITCH_EN = ["english please", "in english", "speak english", "speak in english", "english mein", "english me ",
              "english main", "angrezi mein", "angreji mein", "इंग्लिश में", "अंग्रेज़ी में", "अंग्रेजी में"]
_SWITCH_HI = ["hindi please", "in hindi", "speak hindi", "speak in hindi", "hindi mein", "hindi me ", "hindi main",
              "हिंदी में", "हिन्दी में"]
# Common words that only show up when someone is speaking English
_EN_HINTS = {"the", "is", "my", "i", "am", "was", "has", "have", "not", "please", "money", "failed", "problem",
             "with", "and", "account", "customer", "it", "did", "want", "to", "from", "what", "how", "hello", "yes"}
_HI_HINTS = {"hai", "hain", "mera", "meri", "nahi", "nahin", "kya", "ho", "gaya", "gayi", "ka", "ki", "ke", "se",
             "mein", "paisa", "paise", "aap", "ji", "haan", "kar", "tha", "thi", "kaise"}


def _words(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z']+|[\u0900-\u0963\u0966-\u097F]+|[؀-ۿ]+", text.lower())


def choice(text: str) -> str | None:
    """The caller's answer to 'Hindi or English?'."""
    w = set(_words(text))
    if w & _EN_WORDS:
        return "en"
    if w & _HI_WORDS:
        return "hi"
    return None


def switch_request(text: str) -> str | None:
    """Mid-call 'English please' / 'Hindi mein baat kijiye'."""
    t_ = f" {text.lower()} "
    if any(p in t_ for p in _SWITCH_EN):
        return "en"
    if any(p in t_ for p in _SWITCH_HI):
        return "hi"
    return None


def guess_strict(text: str) -> str | None:
    """'en' for a clearly English sentence, 'hi' for a clearly Hindi one, None when mixed or short (Hinglish stays)."""
    w = _words(text)
    if len(w) < 4:
        return None
    dev = sum(bool(re.search(r"[\u0900-\u097F]", x)) for x in w)
    if dev >= 3 and dev >= len(w) / 2:
        return "hi"
    if dev == 0 and sum(x in _HI_HINTS for x in w) >= 3:     # "Haan ji, 25000 ka tha": Hindi in English letters
        return "hi"
    if dev == 0 and sum(x in _EN_HINTS for x in w) >= 3 and not any(x in _HI_HINTS for x in w):
        return "en"
    return None


def guess(text: str) -> str:
    """Best guess at the language of an utterance (used if the caller skips the language question)."""
    if re.search(r"[ऀ-ॿ؀-ۿ]", text):
        return "hi"
    w = _words(text)
    en, hi = sum(x in _EN_HINTS for x in w), sum(x in _HI_HINTS for x in w)
    return "en" if en > hi else "hi"
