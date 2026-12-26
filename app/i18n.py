"""Customer-facing copy in English, Hindi (Devanagari), Hinglish (Roman) and Tamil (Tamil script).

House rules enforced here (and tested): never the words refund / discount / free / cashback in
a way that could be read as an offer; never a promise of an exact courier time; always a way
out (STOP) in the first message.
"""
from __future__ import annotations

from datetime import date

LANGS = ("en", "hi", "hinglish", "ta")

WEEKDAY = {
    "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    "hinglish": ["Somvar", "Mangalvar", "Budhvar", "Guruvar", "Shukravar", "Shanivar", "Ravivar"],
    "hi": ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"],
    "ta": ["திங்கள்", "செவ்வாய்", "புதன்", "வியாழன்", "வெள்ளி", "சனி", "ஞாயிறு"],
}
MONTH = {
    "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hinglish": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    "hi": ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्तूबर", "नवंबर", "दिसंबर"],
    "ta": ["ஜனவரி", "பிப்ரவரி", "மார்ச்", "ஏப்ரல்", "மே", "ஜூன்", "ஜூலை", "ஆகஸ்ட்", "செப்டம்பர்", "அக்டோபர்", "நவம்பர்", "டிசம்பர்"],
}
SLOT = {
    "en": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
    "hinglish": {"morning": "subah", "afternoon": "dopahar", "evening": "shaam"},
    "hi": {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
    "ta": {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
}
REL = {
    "en": {0: "today", 1: "tomorrow"}, "hinglish": {0: "aaj", 1: "kal"},
    "hi": {0: "आज", 1: "कल"}, "ta": {0: "இன்று", 1: "நாளை"},
}

M: dict[str, dict[str, str]] = {
    # ---------------- opening ----------------
    "hello_friendly": {
        "en": "Hi {name}, this is Dellivery about your {brand} order ({item}).",
        "hi": "नमस्ते {name}, यह Dellivery है — आपके {brand} ऑर्डर ({item}) के बारे में।",
        "hinglish": "Namaste {name}, Dellivery se message hai — aapke {brand} order ({item}) ke baare mein.",
        "ta": "வணக்கம் {name}, இது Dellivery. உங்கள் {brand} ஆர்டர் ({item}) பற்றியது.",
    },
    "hello_formal": {
        "en": "Dear {name}, this is Dellivery regarding your {brand} order ({item}).",
        "hi": "प्रिय {name}, यह Dellivery की ओर से आपके {brand} ऑर्डर ({item}) के संबंध में सूचना है।",
        "hinglish": "Priya {name}, yeh Dellivery ki taraf se aapke {brand} order ({item}) ke sambandh mein soochna hai.",
        "ta": "அன்புள்ள {name}, இது Dellivery. உங்கள் {brand} ஆர்டர் ({item}) தொடர்பான தகவல்.",
    },
    "stop_hint": {
        "en": "Reply STOP to opt out.",
        "hi": "रुकने के लिए STOP लिखें।",
        "hinglish": "Band karne ke liye STOP likhein.",
        "ta": "நிறுத்த STOP என்று அனுப்பவும்.",
    },
    # short questions per reason (also used by reminder / redirect / clarify)
    "q_reschedule": {
        "en": "When should we try again? Tell me a day (today to 3 days ahead, not Sundays) and a time: morning, afternoon or evening.",
        "hi": "हम दोबारा कब आएँ? कृपया दिन (आज से 3 दिन तक, रविवार छोड़कर) और समय बताइए: सुबह, दोपहर या शाम।",
        "hinglish": "Hum dobara kab aayein? Please din (aaj se 3 din tak, Sunday chhodkar) aur time batayein: subah, dopahar ya shaam.",
        "ta": "மீண்டும் எப்போது வரலாம்? நாள் (இன்று முதல் 3 நாட்களுக்குள், ஞாயிறு தவிர) மற்றும் நேரம் (காலை, மதியம் அல்லது மாலை) சொல்லுங்கள்.",
    },
    "q_address": {
        "en": "Please send your house/flat number and street, a nearby landmark and your 6-digit pincode.",
        "hi": "कृपया अपना मकान/फ़्लैट नंबर और गली, पास का कोई लैंडमार्क और 6 अंकों का पिनकोड भेजिए।",
        "hinglish": "Please apna house/flat number aur street, paas ka koi landmark aur 6 digit ka pincode bhejein.",
        "ta": "உங்கள் வீட்டு/பிளாட் எண் மற்றும் தெரு, அருகிலுள்ள அடையாளம் (landmark) மற்றும் 6 இலக்க பின்கோடு அனுப்புங்கள்.",
    },
    "q_cod": {
        "en": "Would you like to pay online instead (we'll send a secure payment link), or tell me a day and time to retry?",
        "hi": "क्या आप ऑनलाइन भुगतान करना चाहेंगे (हम सुरक्षित पेमेंट लिंक भेजेंगे), या दोबारा आने का दिन और समय बताइए?",
        "hinglish": "Kya aap online pay karna chahenge (hum secure payment link bhejenge), ya dobara aane ka din aur time batayein?",
        "ta": "ஆன்லைனில் செலுத்த விரும்புகிறீர்களா (பாதுகாப்பான பேமெண்ட் லிங்க் அனுப்புவோம்), அல்லது மீண்டும் வர வேண்டிய நாள் மற்றும் நேரம் சொல்லுங்கள்.",
    },
    "q_refused": {
        "en": "Do you still want this order? If yes, tell me a day and time (morning, afternoon or evening). If not, I can arrange the return.",
        "hi": "क्या आपको यह ऑर्डर अब भी चाहिए? अगर हाँ, तो दिन और समय बताइए (सुबह, दोपहर या शाम)। अगर नहीं, तो मैं रिटर्न करवा दूँगा।",
        "hinglish": "Kya aapko yeh order ab bhi chahiye? Agar haan, to din aur time batayein (subah, dopahar ya shaam). Agar nahi, to main return arrange kar dunga.",
        "ta": "இந்த ஆர்டர் இன்னும் வேண்டுமா? வேண்டுமெனில் நாள் மற்றும் நேரம் (காலை, மதியம், மாலை) சொல்லுங்கள். வேண்டாமெனில் ரிட்டர்னுக்கு ஏற்பாடு செய்கிறேன்.",
    },
    "ctx_not_reachable": {
        "en": "Our delivery partner couldn't reach you on the last attempt.",
        "hi": "हमारा डिलीवरी पार्टनर पिछली कोशिश में आप तक नहीं पहुँच पाया।",
        "hinglish": "Hamare delivery partner pichhli baar aap tak nahi pahunch paaye.",
        "ta": "கடந்த முறை எங்கள் டெலிவரி பார்ட்னரால் உங்களைத் தொடர்பு கொள்ள முடியவில்லை.",
    },
    "ctx_future": {
        "en": "You asked for delivery on a later date, so the last attempt didn't go through.",
        "hi": "आपने बाद की तारीख़ पर डिलीवरी माँगी थी, इसलिए पिछली कोशिश पूरी नहीं हुई।",
        "hinglish": "Aapne baad ki date par delivery maangi thi, isliye pichhli attempt poori nahi hui.",
        "ta": "நீங்கள் பிந்தைய ஒரு நாளில் டெலிவரி கேட்டிருந்ததால் கடந்த முயற்சி நிறைவடையவில்லை.",
    },
    "ctx_address": {
        "en": "The courier couldn't find your address.",
        "hi": "कूरियर आपका पता नहीं ढूँढ पाया।",
        "hinglish": "Courier aapka address nahi dhoondh paaya.",
        "ta": "கூரியரால் உங்கள் முகவரியைக் கண்டுபிடிக்க முடியவில்லை.",
    },
    "ctx_cod": {
        "en": "Cash on delivery (₹{cod}) wasn't ready at the door.",
        "hi": "डिलीवरी पर नकद (₹{cod}) तैयार नहीं था।",
        "hinglish": "Delivery par cash (₹{cod}) ready nahi tha.",
        "ta": "டெலிவரியின் போது பணம் (₹{cod}) தயாராக இல்லை.",
    },
    "ctx_refused": {
        "en": "The delivery was refused at the door.",
        "hi": "दरवाज़े पर डिलीवरी लेने से मना कर दिया गया।",
        "hinglish": "Darwaze par delivery lene se mana kar diya gaya.",
        "ta": "வாசலில் டெலிவரி மறுக்கப்பட்டது.",
    },
    "reminder": {
        "en": "Hi {name}, a quick reminder about your {brand} order. {q} If we don't hear back, our team will contact you.",
        "hi": "नमस्ते {name}, आपके {brand} ऑर्डर के बारे में एक छोटा रिमाइंडर। {q} जवाब न मिलने पर हमारी टीम आपसे संपर्क करेगी।",
        "hinglish": "Namaste {name}, aapke {brand} order ke baare mein ek chhota reminder. {q} Jawab na milne par hamari team aapse sampark karegi.",
        "ta": "வணக்கம் {name}, உங்கள் {brand} ஆர்டர் பற்றிய நினைவூட்டல். {q} பதில் வராவிட்டால் எங்கள் குழு உங்களைத் தொடர்பு கொள்ளும்.",
    },
    # ---------------- reschedule ----------------
    "ask_day_slot": {
        "en": "Sure. " + "Which day (today to 3 days ahead, not Sunday) and which time: morning, afternoon or evening?",
        "hi": "ज़रूर। कौन सा दिन (आज से 3 दिन तक, रविवार नहीं) और कौन सा समय: सुबह, दोपहर या शाम?",
        "hinglish": "Zaroor. Kaun sa din (aaj se 3 din tak, Sunday nahi) aur kaun sa time: subah, dopahar ya shaam?",
        "ta": "சரி. எந்த நாள் (இன்று முதல் 3 நாட்களுக்குள், ஞாயிறு இல்லை) மற்றும் எந்த நேரம்: காலை, மதியம் அல்லது மாலை?",
    },
    "ask_slot": {
        "en": "Got it, {date}. What time suits you: morning, afternoon or evening?",
        "hi": "ठीक है, {date}। कौन सा समय ठीक रहेगा: सुबह, दोपहर या शाम?",
        "hinglish": "Theek hai, {date}. Kaun sa time theek rahega: subah, dopahar ya shaam?",
        "ta": "சரி, {date}. எந்த நேரம் வசதி: காலை, மதியம் அல்லது மாலை?",
    },
    "ask_day": {
        "en": "Noted, {slot}. Which day? (today to 3 days ahead, not Sunday)",
        "hi": "ठीक है, {slot}। कौन सा दिन? (आज से 3 दिन तक, रविवार नहीं)",
        "hinglish": "Theek hai, {slot}. Kaun sa din? (aaj se 3 din tak, Sunday nahi)",
        "ta": "சரி, {slot}. எந்த நாள்? (இன்று முதல் 3 நாட்களுக்குள், ஞாயிறு இல்லை)",
    },
    "confirm_reattempt": {
        "en": "To confirm: we'll re-attempt delivery on {date}, {slot}. Is that correct? (Yes / No)",
        "hi": "पुष्टि के लिए: हम {date}, {slot} को दोबारा डिलीवरी की कोशिश करेंगे। क्या यह सही है? (हाँ / नहीं)",
        "hinglish": "Confirm karne ke liye: hum {date}, {slot} ko dobara delivery attempt karenge. Kya yeh sahi hai? (Haan / Nahi)",
        "ta": "உறுதிப்படுத்த: {date}, {slot} அன்று மீண்டும் டெலிவரி முயற்சிக்கிறோம். இது சரியா? (ஆம் / இல்லை)",
    },
    "done_reattempt": {
        "en": "Done! Your delivery is rescheduled for {date}, {slot}. Please keep ₹{cod} ready for cash on delivery.",
        "hi": "हो गया! आपकी डिलीवरी {date}, {slot} के लिए दोबारा तय हो गई है। कृपया डिलीवरी पर ₹{cod} नकद तैयार रखें।",
        "hinglish": "Ho gaya! Aapki delivery {date}, {slot} ke liye dobara schedule ho gayi hai. Please delivery par ₹{cod} cash ready rakhein.",
        "ta": "முடிந்தது! உங்கள் டெலிவரி {date}, {slot} அன்று மீண்டும் திட்டமிடப்பட்டுள்ளது. டெலிவரியின் போது ₹{cod} ரொக்கம் தயாராக வைத்திருங்கள்.",
    },
    "done_reattempt_prepaid": {
        "en": "Done! Your delivery is rescheduled for {date}, {slot}.",
        "hi": "हो गया! आपकी डिलीवरी {date}, {slot} के लिए दोबारा तय हो गई है।",
        "hinglish": "Ho gaya! Aapki delivery {date}, {slot} ke liye dobara schedule ho gayi hai.",
        "ta": "முடிந்தது! உங்கள் டெலிவரி {date}, {slot} அன்று மீண்டும் திட்டமிடப்பட்டுள்ளது.",
    },
    "sunday": {
        "en": "Sorry, we can't deliver on Sundays. Please pick another day, for example {alt}.",
        "hi": "क्षमा करें, रविवार को डिलीवरी नहीं होती। कृपया कोई और दिन चुनिए, जैसे {alt}।",
        "hinglish": "Sorry, Sunday ko delivery nahi hoti. Please koi aur din chuniye, jaise {alt}.",
        "ta": "மன்னிக்கவும், ஞாயிற்றுக்கிழமை டெலிவரி இல்லை. வேறு நாளைத் தேர்ந்தெடுக்கவும், எ.கா. {alt}.",
    },
    "out_of_window": {
        "en": "I can book a re-attempt from today up to 3 days ahead (not Sundays). Which day in that range works for you?",
        "hi": "मैं आज से 3 दिन के अंदर (रविवार छोड़कर) ही डिलीवरी तय कर सकता हूँ। इस बीच कौन सा दिन ठीक रहेगा?",
        "hinglish": "Main aaj se 3 din ke andar (Sunday chhodkar) hi delivery book kar sakta hoon. Is beech kaun sa din theek rahega?",
        "ta": "இன்று முதல் 3 நாட்களுக்குள் (ஞாயிறு தவிர) மட்டுமே என்னால் புக் செய்ய முடியும். அந்த வரம்பில் எந்த நாள் வசதி?",
    },
    "slot_passed": {
        "en": "That time slot has already passed for today. Please choose a later slot or another day.",
        "hi": "आज के लिए वह समय निकल चुका है। कृपया बाद का समय या कोई और दिन चुनिए।",
        "hinglish": "Aaj ke liye woh time nikal chuka hai. Please baad ka slot ya koi aur din chuniye.",
        "ta": "இன்றைக்கு அந்த நேரம் முடிந்துவிட்டது. தயவுசெய்து பிந்தைய நேரம் அல்லது வேறு நாளைத் தேர்ந்தெடுக்கவும்.",
    },
    # ---------------- address ----------------
    "ask_address": {
        "en": "Please send your house/flat number and street, a nearby landmark and your 6-digit pincode.",
        "hi": "कृपया अपना मकान/फ़्लैट नंबर और गली, पास का लैंडमार्क और 6 अंकों का पिनकोड भेजिए।",
        "hinglish": "Please apna house/flat number aur street, paas ka landmark aur 6 digit ka pincode bhejein.",
        "ta": "உங்கள் வீட்டு/பிளாட் எண் மற்றும் தெரு, அருகிலுள்ள அடையாளம் மற்றும் 6 இலக்க பின்கோடு அனுப்புங்கள்.",
    },
    "ask_house": {
        "en": "I still need your house/flat number and street. Could you send it?",
        "hi": "मुझे अभी भी आपका मकान/फ़्लैट नंबर और गली चाहिए। क्या आप भेज सकते हैं?",
        "hinglish": "Mujhe abhi bhi aapka house/flat number aur street chahiye. Kya aap bhej sakte hain?",
        "ta": "உங்கள் வீட்டு/பிளாட் எண் மற்றும் தெரு இன்னும் தேவை. அனுப்ப முடியுமா?",
    },
    "ask_landmark": {
        "en": "Thanks. Is there a nearby landmark (a shop, temple, bank) that helps the courier? If there isn't one, reply 'no landmark'.",
        "hi": "धन्यवाद। क्या पास में कोई लैंडमार्क (दुकान, मंदिर, बैंक) है जिससे कूरियर को मदद मिले? अगर नहीं है तो 'लैंडमार्क नहीं' लिखिए।",
        "hinglish": "Thanks. Kya paas mein koi landmark (dukaan, mandir, bank) hai jo courier ki madad kare? Agar nahi hai to 'landmark nahi' likhein.",
        "ta": "நன்றி. கூரியருக்கு உதவும் அருகிலுள்ள அடையாளம் (கடை, கோயில், வங்கி) உள்ளதா? இல்லையெனில் 'landmark இல்லை' என்று அனுப்புங்கள்.",
    },
    "ask_pincode": {
        "en": "What is your 6-digit pincode?",
        "hi": "आपका 6 अंकों का पिनकोड क्या है?",
        "hinglish": "Aapka 6 digit ka pincode kya hai?",
        "ta": "உங்கள் 6 இலக்க பின்கோடு என்ன?",
    },
    "bad_pincode": {
        "en": "That pincode ({bad}) doesn't look right, a pincode has exactly 6 digits. Please send the correct 6-digit pincode.",
        "hi": "यह पिनकोड ({bad}) सही नहीं लग रहा, पिनकोड में ठीक 6 अंक होते हैं। कृपया सही 6 अंकों का पिनकोड भेजिए।",
        "hinglish": "Yeh pincode ({bad}) sahi nahi lag raha, pincode mein exactly 6 digit hote hain. Please sahi 6 digit ka pincode bhejein.",
        "ta": "இந்த பின்கோடு ({bad}) சரியாகத் தெரியவில்லை, பின்கோடு சரியாக 6 இலக்கங்கள் கொண்டது. சரியான 6 இலக்க பின்கோடு அனுப்புங்கள்.",
    },
    "pincode_unserviceable": {
        "en": "Sorry, we can't deliver to pincode {pincode}. Do you have another pincode or address where we can deliver?",
        "hi": "क्षमा करें, हम पिनकोड {pincode} पर डिलीवरी नहीं कर सकते। क्या कोई दूसरा पिनकोड या पता है जहाँ हम डिलीवर कर सकें?",
        "hinglish": "Sorry, hum pincode {pincode} par delivery nahi kar sakte. Kya koi dusra pincode ya address hai jahan hum deliver kar sakein?",
        "ta": "மன்னிக்கவும், பின்கோடு {pincode} க்கு எங்களால் டெலிவரி செய்ய முடியாது. வேறு பின்கோடு அல்லது முகவரி உள்ளதா?",
    },
    "confirm_address": {
        "en": "Please confirm your address:\n{line1}\nLandmark: {landmark}\nCity: {city}, Pincode: {pincode}\nIs this correct? (Yes / No)",
        "hi": "कृपया अपना पता पुष्टि करें:\n{line1}\nलैंडमार्क: {landmark}\nशहर: {city}, पिनकोड: {pincode}\nक्या यह सही है? (हाँ / नहीं)",
        "hinglish": "Please apna address confirm karein:\n{line1}\nLandmark: {landmark}\nCity: {city}, Pincode: {pincode}\nKya yeh sahi hai? (Haan / Nahi)",
        "ta": "உங்கள் முகவரியை உறுதிப்படுத்தவும்:\n{line1}\nஅடையாளம்: {landmark}\nநகரம்: {city}, பின்கோடு: {pincode}\nஇது சரியா? (ஆம் / இல்லை)",
    },
    "done_address": {
        "en": "Thank you! Your address is updated, and the courier will see it on the next run.",
        "hi": "धन्यवाद! आपका पता अपडेट हो गया है, कूरियर को अगली बार यह दिखेगा।",
        "hinglish": "Thank you! Aapka address update ho gaya hai, courier ko agli baar yeh dikhega.",
        "ta": "நன்றி! உங்கள் முகவரி புதுப்பிக்கப்பட்டது, கூரியருக்கு அடுத்த முறை அது தெரியும்.",
    },
    # ---------------- prepaid / rto ----------------
    "confirm_prepaid": {
        "en": "To confirm: switch this order from cash on delivery to online payment (₹{cod}). A secure payment link will be sent to you. Is that OK? (Yes / No)",
        "hi": "पुष्टि के लिए: इस ऑर्डर को कैश ऑन डिलीवरी से ऑनलाइन भुगतान (₹{cod}) में बदल दूँ? आपको सुरक्षित पेमेंट लिंक भेजा जाएगा। क्या ठीक है? (हाँ / नहीं)",
        "hinglish": "Confirm karne ke liye: is order ko cash on delivery se online payment (₹{cod}) mein badal doon? Aapko secure payment link bheja jayega. Kya theek hai? (Haan / Nahi)",
        "ta": "உறுதிப்படுத்த: இந்த ஆர்டரை ரொக்கத்திலிருந்து ஆன்லைன் பேமெண்டாக (₹{cod}) மாற்றவா? பாதுகாப்பான பேமெண்ட் லிங்க் அனுப்பப்படும். சரியா? (ஆம் / இல்லை)",
    },
    "done_prepaid": {
        "en": "Done! This order is now set to online payment. You'll receive a secure payment link, and delivery follows once it's paid.",
        "hi": "हो गया! यह ऑर्डर अब ऑनलाइन भुगतान पर है। आपको सुरक्षित पेमेंट लिंक मिलेगा, भुगतान के बाद डिलीवरी होगी।",
        "hinglish": "Ho gaya! Yeh order ab online payment par hai. Aapko secure payment link milega, payment ke baad delivery hogi.",
        "ta": "முடிந்தது! இந்த ஆர்டர் இப்போது ஆன்லைன் பேமெண்டுக்கு மாற்றப்பட்டது. பாதுகாப்பான பேமெண்ட் லிங்க் வரும், பணம் செலுத்தியதும் டெலிவரி நடைபெறும்.",
    },
    "confirm_rto": {
        "en": "I understand. I'll mark this order to be returned to the seller, so it won't be delivered. Is that correct? (Yes / No)",
        "hi": "समझ गया। मैं इस ऑर्डर को विक्रेता को वापस भेजने के लिए मार्क कर दूँगा, यानी डिलीवरी नहीं होगी। क्या यह सही है? (हाँ / नहीं)",
        "hinglish": "Samajh gaya. Main is order ko seller ko return ke liye mark kar dunga, yaani delivery nahi hogi. Kya yeh sahi hai? (Haan / Nahi)",
        "ta": "புரிந்தது. இந்த ஆர்டரை விற்பனையாளருக்குத் திருப்பி அனுப்ப குறிக்கிறேன், அதனால் டெலிவரி நடக்காது. இது சரியா? (ஆம் / இல்லை)",
    },
    "done_rto": {
        "en": "Understood. Your order is marked for return and won't be delivered. Sorry for the trouble.",
        "hi": "ठीक है। आपका ऑर्डर वापसी के लिए मार्क हो गया है और डिलीवर नहीं होगा। असुविधा के लिए क्षमा करें।",
        "hinglish": "Theek hai. Aapka order return ke liye mark ho gaya hai aur deliver nahi hoga. Asuvidha ke liye sorry.",
        "ta": "புரிந்தது. உங்கள் ஆர்டர் திருப்பி அனுப்ப குறிக்கப்பட்டது, டெலிவரி நடக்காது. சிரமத்திற்கு மன்னிக்கவும்.",
    },
    # ---------------- guard rails ----------------
    "no_promise": {
        "en": "I understand, but I'm not able to offer any price changes or money-back promises. I can arrange a new delivery attempt or mark the order for return. Which would you prefer?",
        "hi": "मैं समझता हूँ, लेकिन मैं कीमत में बदलाव या पैसे लौटाने का कोई वादा नहीं कर सकता। मैं दोबारा डिलीवरी करवा सकता हूँ या ऑर्डर वापसी के लिए मार्क कर सकता हूँ। आप क्या चाहेंगे?",
        "hinglish": "Main samajhta hoon, lekin main price mein badlav ya paise lautane ka koi vaada nahi kar sakta. Main dobara delivery arrange kar sakta hoon ya order return ke liye mark kar sakta hoon. Aap kya chahenge?",
        "ta": "புரிகிறது, ஆனால் விலை மாற்றம் அல்லது பணம் திரும்பத் தருவது குறித்த எந்த வாக்குறுதியையும் என்னால் தர முடியாது. புதிய டெலிவரி முயற்சிக்கு ஏற்பாடு செய்யலாம் அல்லது ஆர்டரைத் திருப்பி அனுப்பலாம். எதை விரும்புகிறீர்கள்?",
    },
    "stop_ack": {
        "en": "Understood. You've been opted out and we won't message you again.",
        "hi": "समझ गया। आपको सूची से हटा दिया गया है, हम आपको दोबारा मैसेज नहीं करेंगे।",
        "hinglish": "Samajh gaya. Aapko opt-out kar diya gaya hai, hum aapko dobara message nahi karenge.",
        "ta": "புரிந்தது. நீங்கள் விலகிவிட்டீர்கள், இனி உங்களுக்கு செய்தி அனுப்ப மாட்டோம்.",
    },
    "abuse_close": {
        "en": "I'm sorry for the trouble, and I won't send more automated messages. If you need help with this order, our support team will gladly assist; just reply here and a person will pick it up.",
        "hi": "असुविधा के लिए क्षमा करें, मैं अब और स्वचालित मैसेज नहीं भेजूँगा। इस ऑर्डर में मदद चाहिए तो हमारी सपोर्ट टीम खुशी से मदद करेगी; बस यहीं जवाब दीजिए, कोई व्यक्ति संभाल लेगा।",
        "hinglish": "Asuvidha ke liye sorry, main ab aur automated message nahi bhejunga. Is order mein madad chahiye to hamari support team khushi se madad karegi; bas yahin reply karein, koi insaan sambhal lega.",
        "ta": "சிரமத்திற்கு மன்னிக்கவும், இனி தானியங்கி செய்திகள் அனுப்ப மாட்டேன். இந்த ஆர்டரில் உதவி தேவைப்பட்டால் எங்கள் சப்போர்ட் குழு மகிழ்ச்சியுடன் உதவும்; இங்கேயே பதிலளியுங்கள், ஒருவர் பார்த்துக்கொள்வார்.",
    },
    "redirect": {
        "en": "I can only help with your {brand} delivery here. {q}",
        "hi": "मैं यहाँ सिर्फ़ आपकी {brand} डिलीवरी में मदद कर सकता हूँ। {q}",
        "hinglish": "Main yahan sirf aapki {brand} delivery mein madad kar sakta hoon. {q}",
        "ta": "இங்கே உங்கள் {brand} டெலிவரி தொடர்பாக மட்டுமே என்னால் உதவ முடியும். {q}",
    },
    "clarify": {
        "en": "Sorry, I didn't quite get that. {q}",
        "hi": "क्षमा करें, मैं समझ नहीं पाया। {q}",
        "hinglish": "Sorry, main samajh nahi paaya. {q}",
        "ta": "மன்னிக்கவும், புரியவில்லை. {q}",
    },
    "ask_what_instead": {
        "en": "No problem. Would you like a new delivery day and time, or should I arrange a return?",
        "hi": "कोई बात नहीं। क्या आप नया डिलीवरी दिन और समय चाहेंगे, या मैं रिटर्न करवा दूँ?",
        "hinglish": "Koi baat nahi. Kya aap naya delivery din aur time chahenge, ya main return arrange kar doon?",
        "ta": "பரவாயில்லை. புதிய டெலிவரி நாள் மற்றும் நேரம் வேண்டுமா, அல்லது ரிட்டர்னுக்கு ஏற்பாடு செய்யவா?",
    },
    "confirm_nudge": {
        "en": "Please reply Yes to confirm, or tell me what to change.",
        "hi": "पुष्टि के लिए 'हाँ' लिखिए, या बताइए कि क्या बदलना है।",
        "hinglish": "Confirm karne ke liye 'Haan' likhein, ya batayein kya badalna hai.",
        "ta": "உறுதிப்படுத்த 'ஆம்' என்று பதிலளியுங்கள், அல்லது என்ன மாற்ற வேண்டும் என்று சொல்லுங்கள்.",
    },
    "already_done": {
        "en": "This is already updated. If you need any change, our support team will help you.",
        "hi": "यह पहले ही अपडेट हो चुका है। कोई बदलाव चाहिए तो हमारी सपोर्ट टीम आपकी मदद करेगी।",
        "hinglish": "Yeh pehle hi update ho chuka hai. Koi badlav chahiye to hamari support team aapki madad karegi.",
        "ta": "இது ஏற்கனவே புதுப்பிக்கப்பட்டுள்ளது. மாற்றம் தேவைப்பட்டால் எங்கள் சப்போர்ட் குழு உதவும்.",
    },
    "write_pending": {
        "en": "I've noted your request, but our system is slow right now. Our team will confirm it with you shortly.",
        "hi": "मैंने आपका अनुरोध नोट कर लिया है, लेकिन अभी सिस्टम धीमा है। हमारी टीम जल्द ही आपको पुष्टि करेगी।",
        "hinglish": "Maine aapka request note kar liya hai, lekin abhi system slow hai. Hamari team jaldi aapko confirm karegi.",
        "ta": "உங்கள் கோரிக்கையைப் பதிவு செய்துள்ளேன், ஆனால் இப்போது சிஸ்டம் மெதுவாக உள்ளது. எங்கள் குழு விரைவில் உறுதிப்படுத்தும்.",
    },
    "write_rejected": {
        "en": "Sorry, I couldn't complete that automatically. Our team will take it from here.",
        "hi": "क्षमा करें, मैं इसे अपने आप पूरा नहीं कर पाया। हमारी टीम आगे संभाल लेगी।",
        "hinglish": "Sorry, main ise automatically complete nahi kar paaya. Hamari team aage sambhal legi.",
        "ta": "மன்னிக்கவும், இதை தானாக முடிக்க முடியவில்லை. எங்கள் குழு தொடர்ந்து பார்த்துக்கொள்ளும்.",
    },
    "human_joined": {
        "en": "A support executive has joined this chat and will help you from here.",
        "hi": "एक सपोर्ट एग्ज़ीक्यूटिव इस चैट में जुड़ गए हैं और अब आपकी मदद करेंगे।",
        "hinglish": "Ek support executive is chat mein aa gaye hain aur ab aapki madad karenge.",
        "ta": "ஒரு சப்போர்ட் நிர்வாகி இந்த உரையாடலில் இணைந்துள்ளார், இனி அவர் உதவுவார்.",
    },
    "not_allowed": {
        "en": "I'll pass this to our team so they can help you with that.",
        "hi": "मैं इसे अपनी टीम को दे देता हूँ ताकि वे आपकी मदद कर सकें।",
        "hinglish": "Main ise apni team ko de deta hoon taaki woh aapki madad kar sakein.",
        "ta": "இதில் உங்களுக்கு உதவ எங்கள் குழுவிடம் ஒப்படைக்கிறேன்.",
    },
}

REASON_CTX = {
    "CUSTOMER_NOT_REACHABLE": ("ctx_not_reachable", "q_reschedule"),
    "FUTURE_DELIVERY_REQUESTED": ("ctx_future", "q_reschedule"),
    "ADDRESS_ISSUE": ("ctx_address", "q_address"),
    "COD_NOT_READY": ("ctx_cod", "q_cod"),
    "CUSTOMER_REFUSED": ("ctx_refused", "q_refused"),
}


class Msg(str):
    """A rendered template that remembers which template it came from (used by the polish layer)."""
    key: str | None = None


def t(key: str, lang: str, **kw) -> str:
    lang = lang if lang in LANGS else "en"
    s = M[key].get(lang) or M[key]["en"]
    out = Msg(s.format(**kw) if kw else s)
    out.key = key
    return out


def slot_name(slot: str, lang: str) -> str:
    return SLOT.get(lang, SLOT["en"])[slot]


def fmt_date(d: date, lang: str, offset: int | None = None) -> str:
    lang = lang if lang in LANGS else "en"
    s = f"{WEEKDAY[lang][d.weekday()]}, {d.day} {MONTH[lang][d.month - 1]}"
    if offset in (0, 1):
        s += f" ({REL[lang][offset]})"
    return s


def question_for(reason: str, lang: str, **kw) -> str:
    return t(REASON_CTX.get(reason, REASON_CTX["CUSTOMER_NOT_REACHABLE"])[1], lang, **kw)


def greeting(reason: str, lang: str, tone: str = "friendly", **kw) -> str:
    ctx_key, q_key = REASON_CTX.get(reason, REASON_CTX["CUSTOMER_NOT_REACHABLE"])
    hello = t("hello_formal" if tone == "formal" else "hello_friendly", lang, **kw)
    return f"{hello} {t(ctx_key, lang, **kw)} {t(q_key, lang, **kw)} {t('stop_hint', lang)}"
