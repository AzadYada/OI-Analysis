"""
ui/ai_explainer.py — AI-powered plain-English market explanation.

Uses the Anthropic Claude API to:
  1. Explain current PCR reading in plain English
  2. Describe the VWAP relationship
  3. Interpret the trade signal
  4. Highlight any conflicts or cautions
"""
from __future__ import annotations
import json
from typing import Optional


class AIExplainer:
    """
    Calls Claude to generate a plain-English market explanation.
    Can be used in the Streamlit app (fetches via API call from browser
    artifact context) or directly server-side.
    """

    SYSTEM_PROMPT = """You are a professional derivatives trader and market analyst 
specializing in NSE options. You explain market conditions clearly and concisely 
to retail traders.

When given PCR and VWAP data, you:
1. Explain what the PCR reading means in plain English (not jargon-heavy)
2. Interpret institutional positioning based on OI data
3. Assess the VWAP relationship
4. Give a clear, actionable summary (1-2 sentences)
5. Highlight any risks or conflicts in the data

Keep responses under 200 words. Be direct, not verbose. 
Format: use bullet points for readability.
"""

    def explain(self, metrics: dict) -> str:
        """
        Generate an explanation for the current market conditions.
        Returns a markdown string.
        """
        if not metrics:
            return "_No data available for explanation._"

        prompt = self._build_prompt(metrics)

        try:
            import requests
            response = requests.post(
                "https://api.anthropic.com/v1/messages",
                headers={"Content-Type": "application/json"},
                json={
                    "model": "claude-sonnet-4-6",
                    "max_tokens": 400,
                    "system": self.SYSTEM_PROMPT,
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=15,
            )
            data = response.json()
            if "content" in data and data["content"]:
                return data["content"][0].get("text", "_No response._")
        except Exception as exc:
            pass

        # Fallback: rule-based explanation
        return self._rule_based_explanation(metrics)

    def _build_prompt(self, metrics: dict) -> str:
        pcr = metrics.get("pcr_atm2") or metrics.get("pcr_atm1")
        bias = metrics.get("bias", "NEUTRAL")
        spot = metrics.get("spot_price") or metrics.get("spot", 0)
        vwap = metrics.get("vwap", 0)
        signal = metrics.get("signal", "WAIT")
        score = metrics.get("confirmation_score", 0)
        atm = metrics.get("atm_strike", 0)

        vwap_rel = "above" if spot > (vwap or 0) else "below"
        vwap_dist = abs(spot - (vwap or spot))

        return f"""
Current market conditions for NSE option chain analysis:

- Symbol: NIFTY
- Spot Price: ₹{spot:,.0f}
- ATM Strike (locked 9:30 AM): {atm}
- PCR (ATM±2, Change in OI): {f"{pcr:.3f}" if pcr else "calculating..."}
- Directional Bias: {bias}
- PCR Confirmation Score: {score}/3 (versions agreeing)
- VWAP: ₹{vwap:,.0f} (spot is {vwap_rel} VWAP by ₹{vwap_dist:.0f})
- Current Signal: {signal}

Please explain:
1. What this PCR reading tells us about institutional positioning
2. Whether the VWAP relationship supports or contradicts the PCR bias
3. Whether this setup is worth acting on and why
"""

    def _rule_based_explanation(self, metrics: dict) -> str:
        """Fallback explanation when API is unavailable."""
        pcr = metrics.get("pcr_atm2") or metrics.get("pcr_atm1")
        bias = metrics.get("bias", "NEUTRAL")
        spot = metrics.get("spot_price") or metrics.get("spot", 0)
        vwap = metrics.get("vwap")
        score = metrics.get("confirmation_score", 0)
        signal = metrics.get("signal", "WAIT")

        lines = ["**📊 Market Conditions Analysis**\n"]

        # PCR interpretation
        if pcr:
            if pcr >= 1.5:
                lines.append(f"- **PCR {pcr:.3f} (Very Bullish):** Heavy put writing at ATM strikes signals strong institutional support. Market makers expect the index to hold or rise.")
            elif pcr >= 1.2:
                lines.append(f"- **PCR {pcr:.3f} (Bullish):** More puts being written than calls — bulls are writing puts (collecting premium), suggesting they expect upside.")
            elif pcr <= 0.5:
                lines.append(f"- **PCR {pcr:.3f} (Very Bearish):** Aggressive call writing — institutions are selling calls, expressing confidence the market won't rally. Bearish signal.")
            elif pcr <= 0.8:
                lines.append(f"- **PCR {pcr:.3f} (Bearish):** Call writing dominates — resistance being built. Bears in control.")
            else:
                lines.append(f"- **PCR {pcr:.3f} (Neutral):** Balanced put/call writing — market is range-bound. No clear directional edge.")

        # Confirmation
        lines.append(f"- **Confirmation:** {score}/3 PCR versions agree with the {bias} bias. {'Strong conviction.' if score == 3 else 'Mixed signals — exercise caution.' if score < 2 else 'Moderate agreement.'}")

        # VWAP
        if vwap and spot:
            diff = spot - vwap
            if abs(diff) < 15:
                lines.append(f"- **VWAP:** Spot (₹{spot:,.0f}) is very close to VWAP (₹{vwap:,.0f}) — watch for rejection candle at this level.")
            elif diff > 0:
                lines.append(f"- **VWAP:** Spot is ₹{diff:.0f} above VWAP. In a bullish setup, a pullback to VWAP and rejection is the ideal entry.")
            else:
                lines.append(f"- **VWAP:** Spot is ₹{abs(diff):.0f} below VWAP. In a bearish setup, a rally to VWAP and rejection is the ideal entry.")

        # Signal
        signal_text = {
            "BUY": "✅ **BUY signal active** — conditions align for a long CE trade.",
            "SELL": "🔴 **SELL signal active** — conditions align for a long PE trade.",
            "WAIT": "⏳ **Waiting** — PCR bias forming but VWAP confirmation needed.",
            "AVOID": "⛔ **Avoid** — too late in the session for new entries.",
        }
        lines.append(f"- {signal_text.get(signal, signal)}")

        return "\n".join(lines)
