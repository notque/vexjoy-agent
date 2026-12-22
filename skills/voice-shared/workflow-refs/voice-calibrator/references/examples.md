# Calibration example

Profile: 75% direct-fact openings, mixed short and medium sentences, single-sentence paragraphs for impact, specific numbers, active voice, no hedging.

**Default:**

> In today's fast-paced development environment, Docker builds can become a significant bottleneck that impacts developer productivity. There are various strategies that teams can employ to optimize their build times.

**Calibrated:**

> Docker builds on this project took 8 minutes. That's too long.
>
> Here's how we got it under 90 seconds.
>
> The fix was straightforward: layer ordering was wrong. Every code change invalidated the dependency layer. Flipping two lines in the Dockerfile cut 6 minutes immediately.

Take the numbers from real sources. Do not invent them to match a voice.
