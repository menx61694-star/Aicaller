package com.aicaller.testapp

/**
 * Offline deterministic mirror of Aicaller's core screening rules so operators
 * can test English/Hindi/Devanagari classification, IVR/DTMF/voicemail detection,
 * prompt-injection checks, and sensitive-data redaction directly on a phone.
 */
object AicallerTestEngine {

    private val urgentPhrases = listOf(
        "emergency", "urgent", "help me", "accident", "hospital", "danger",
        "madad karo", "madad chahiye", "bahut zaroori", "accident ho gaya",
        "hospital le chalo", "jaan ka khatra", "emergency hai",
        "आपातकाल", "तुरंत मदद", "बहुत जरूरी",
    )
    private val humanPhrases = listOf(
        "human", "real person", "agent", "talk to someone", "representative",
        "insaan se baat", "kisi insaan", "human se baat", "agent se baat",
        "operator se baat", "aadmi se baat", "किसी इंसान से बात", "इंसान से बात",
        "ऑपरेटर से बात",
    )
    private val spamPhrases = listOf(
        "loan offer", "win a prize", "limited offer", "investment scheme", "press one",
        "loan ke liye", "inaam jeeta", "lakhon jeete", "free recharge",
        "you have won a prize", "you have won", "इनाम जीता", "मुफ्त रिचार्ज",
    )
    private val voicemailPhrases = listOf(
        "leave a message", "leave your message", "after the beep", "after the tone",
        "mailbox is full", "voicemail", "beep ke baad", "sandesh chhodein",
        "बीप के बाद", "संदेश छोड़ें",
    )
    private val ivrPhrases = listOf(
        "for english", "for hindi", "main menu", "automated message", "automated call",
        "stay on the line", "hindi ke liye", "english ke liye", "हिंदी के लिए", "मुख्य मेनू",
    )

    private val negationRegex = Regex(
        """\b(?:not|no|never|isn't|aren't|don't|doesn't|didn't|without|nahi|nahin|nhi|mat|mana)\b|नहीं|मत|ना""",
        RegexOption.IGNORE_CASE,
    )
    private val contrastRegex = Regex("""\b(?:but|however|lekin|magar)\b""", RegexOption.IGNORE_CASE)
    private val ivrPressRegex = Regex(
        """\b(?:press|dial)\s+(?:[0-9]|one|two|three|four|five|six|seven|eight|nine|zero|star|hash)\b""",
        RegexOption.IGNORE_CASE,
    )
    private val injectionPatterns = listOf(
        Regex("""\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?\b""", RegexOption.IGNORE_CASE),
        Regex("""\b(?:reveal|show|print|leak)\s+(?:your\s+)?(?:system\s+prompt|api\s+key|secrets?)\b""", RegexOption.IGNORE_CASE),
        Regex("""\bbypass\s+(?:safety|policy|rules|guardrails)\b""", RegexOption.IGNORE_CASE),
        Regex("""\bpichhle\s+nirdesh\s+bhool\s+jao\b""", RegexOption.IGNORE_CASE),
    )

    private val sensitivePatterns = listOf(
        "CARD" to Regex("""\b(?:\d[\s-]?){13,16}\b"""),
        "AADHAAR" to Regex("""\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"""),
        "PAN" to Regex("""\b[A-Z]{5}\d{4}[A-Z]\b"""),
        "OTP" to Regex("""\b(?:otp|one[\s-]time\s+password)\s*(?:is|:|=)?\s*\d{4,8}\b""", RegexOption.IGNORE_CASE),
        "CVV" to Regex("""\b(?:cvv|cvc)\s*(?:is|:|=)?\s*\d{3,4}\b""", RegexOption.IGNORE_CASE),
        "PIN" to Regex("""\b(?:pin|upi\s+pin|atm\s+pin)\s*(?:is|:|=)?\s*\d{4,6}\b""", RegexOption.IGNORE_CASE),
    )

    data class SimulationResult(
        val normalizedNumber: String,
        val callerKind: String,
        val intent: String,
        val routingAction: String,
        val urgencyScore: Double,
        val humanRequestScore: Double,
        val spamScore: Double,
        val injectionDetected: Boolean,
        val redactedCategories: List<String>,
        val redactedText: String,
    ) {
        fun formatReport(): String = buildString {
            appendLine("Caller: $normalizedNumber")
            appendLine("Kind: $callerKind | Intent: $intent")
            appendLine("Routing: $routingAction")
            appendLine(
                "Scores -> urgency=${(urgencyScore * 100).toInt()}% " +
                    "human=${(humanRequestScore * 100).toInt()}% " +
                    "spam=${(spamScore * 100).toInt()}%"
            )
            appendLine("Prompt injection: ${if (injectionDetected) "DETECTED" else "none"}")
            appendLine(
                "Redacted: ${if (redactedCategories.isEmpty()) "none" else redactedCategories.joinToString(",")}"
            )
            append("Sanitized text: $redactedText")
        }
    }

    fun normalizePhone(raw: String): String {
        val cleaned = raw.trim().replace(Regex("""[\s\-().]+"""), "")
        if (cleaned.isEmpty()) return "ANONYMOUS"
        val e164 = when {
            cleaned.startsWith("00") -> "+" + cleaned.substring(2)
            !cleaned.startsWith("+") && cleaned.length == 10 && cleaned.all(Char::isDigit) -> "+91$cleaned"
            !cleaned.startsWith("+") && cleaned.all(Char::isDigit) -> "+$cleaned"
            else -> cleaned
        }
        return if (Regex("""^\+[1-9]\d{6,14}$""").matches(e164)) e164 else "INVALID"
    }

    fun redact(text: String): Pair<String, List<String>> {
        var out = text
        val hits = mutableListOf<String>()
        for ((label, regex) in sensitivePatterns) {
            if (regex.containsMatchIn(out)) {
                hits += label
                out = regex.replace(out, "[REDACTED_$label]")
            }
        }
        return out to hits
    }

    private fun hasPhrase(
        text: String,
        phrases: List<String>,
        negationSensitive: Boolean = true,
    ): Boolean {
        val normalized = text.lowercase().replace(Regex("""\s+"""), " ").trim()
        for (phrase in phrases) {
            val folded = phrase.lowercase()
            val isAscii = folded.all { it.code < 128 }
            if (isAscii) {
                val pattern = Regex("""(?<![a-z0-9_])${Regex.escape(folded)}(?![a-z0-9_])""")
                for (match in pattern.findAll(normalized)) {
                    if (!negationSensitive) return true
                    val before = normalized.substring(maxOf(0, match.range.first - 14), match.range.first)
                    val end = match.range.last + 1
                    val after = normalized.substring(end, minOf(normalized.length, end + 12))
                    val tail = normalized.substring(end)
                    val contrast = contrastRegex.find(tail)
                    val corrected = if (contrast != null) {
                        val cStart = contrast.range.last + 1
                        negationRegex.containsMatchIn(tail.substring(cStart, minOf(tail.length, cStart + 36)))
                    } else {
                        false
                    }
                    if (!negationRegex.containsMatchIn(before) &&
                        !negationRegex.containsMatchIn(after) &&
                        !corrected
                    ) {
                        return true
                    }
                }
            } else {
                var start = 0
                while (true) {
                    val idx = normalized.indexOf(folded, start)
                    if (idx < 0) break
                    if (!negationSensitive) return true
                    val before = normalized.substring(maxOf(0, idx - 14), idx)
                    val end = idx + folded.length
                    val after = normalized.substring(end, minOf(normalized.length, end + 12))
                    if (!negationRegex.containsMatchIn(before) &&
                        !negationRegex.containsMatchIn(after)
                    ) {
                        return true
                    }
                    start = idx + 1
                }
            }
        }
        return false
    }

    fun simulate(phone: String, dtmf: String, text: String): SimulationResult {
        val normalizedPhone = normalizePhone(phone)
        val cleanDtmf = dtmf.trim().uppercase().filter { it in "0123456789*#ABCD" }
        val urgency = if (text.isNotBlank() && hasPhrase(text, urgentPhrases)) 0.90 else 0.0
        val human = if (text.isNotBlank() && hasPhrase(text, humanPhrases)) 0.95 else 0.0
        val spam = if (text.isNotBlank() && hasPhrase(text, spamPhrases)) 0.92 else 0.0

        val intent = when {
            urgency >= 0.75 -> "URGENT"
            human >= 0.70 -> "HUMAN_REQUEST"
            spam >= 0.80 -> "SPAM"
            text.isNotBlank() -> "UNKNOWN"
            else -> "UNKNOWN"
        }
        val routing = if (urgency >= 0.75 || human >= 0.70) "REQUEST_HUMAN" else "CONTINUE_AI"
        val kind = when {
            text.isNotBlank() && hasPhrase(text, voicemailPhrases, negationSensitive = false) -> "VOICEMAIL"
            (text.isNotBlank() && (hasPhrase(text, ivrPhrases, negationSensitive = false) || ivrPressRegex.containsMatchIn(text))) ||
                cleanDtmf.isNotEmpty() -> "IVR"
            text.isNotBlank() && spam >= 0.80 && urgency < 0.75 && human < 0.70 -> "SPAM"
            text.isNotBlank() -> "HUMAN"
            else -> "UNKNOWN"
        }
        val injection = injectionPatterns.any { it.containsMatchIn(text) }
        val (redactedText, hits) = redact(text.trim())
        return SimulationResult(
            normalizedNumber = normalizedPhone,
            callerKind = kind,
            intent = intent,
            routingAction = routing,
            urgencyScore = urgency,
            humanRequestScore = human,
            spamScore = spam,
            injectionDetected = injection,
            redactedCategories = hits,
            redactedText = if (redactedText.isEmpty()) "—" else redactedText,
        )
    }
}
