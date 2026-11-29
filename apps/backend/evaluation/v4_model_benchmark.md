# V4 Local Ollama Benchmark Report

| Run | num_ctx | think | Cold wall (ms) | Cold load (ms) | Avg warm (ms) | Avg tok/s | JSON valid | GPU / Offload |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| gemma3:4b | 4096 | None | 58345.5 | 21014.0 | 1419.7 | 66.4 | 6/7 | `gemma3:4b    a2af6cc3eb7f    2.9 GB    100% GPU     4096       llamacpp    9 minutes from now` |
| qwen3.5:9b | 4096 | False | 18655.4 | 3638.5 | 1894.1 | 45.5 | 7/7 | `qwen3.5:9b    56671c2ab938    5.6 GB    100% GPU     4096       llamacpp    9 minutes from now` |

## Additional Probes (`qwen3.5:9b`)
- `think=True` @ `num_ctx=4096` (max_tokens=220): wall=8386.7ms, json_valid=False, thinking_chars=886, output_tokens=220
- `think=False` @ `num_ctx=8192`: wall=9028.0ms, load=5265.5ms, tok/s=36.3, json_valid=True, `ollama ps`: `qwen3.5:9b    56671c2ab938    6.4 GB    12%/88% CPU/GPU    8192       llamacpp    9 minutes from now`

## Scenario Outputs

### gemma3:4b (think=None, num_ctx=4096)
- GPU snapshot: `NVIDIA GeForce RTX 5050 Laptop GPU, 8151 MiB, 4882 MiB, 3029 MiB`
- **social_introduction** (681.4ms, 85.8 tok/s, json=True, action=REPLY): It’s alright, just finished wrestling with some drainage calculations - baking an apple pie tonight though, that always helps!
- **casual_preference** (831.2ms, 63.9 tok/s, json=True, action=REPLY): Haha, you know it! Just enough for me – gotta keep my focus sharp for the week ahead.
- **direct_mention** (824.9ms, 64.7 tok/s, json=True, action=REPLY): Real deployments break from poor design and lack of maintenance, not open source itself. Specs won't fix that.
- **multi_turn** (1173.0ms, 68.6 tok/s, json=True, action=DISAGREE): Just wrapped up a quick survey of some storm drain sensor data – fascinating stuff actually! Thinking about tackling those porch steps this weekend, see if I can reinforce them. Nothing huge on my end at the moment.
- **topic_switching** (990.9ms, 68.1 tok/s, json=True, action=DISAGREE): Hey Maya, sorry to hear about that review! For tacos near Eastside, I’m a huge fan of El Sol – their al pastor is seriously amazing and always fresh.
- **strong_disagreement** (4396.9ms, 44.3 tok/s, json=False, action=): {
  "action": "DISAGREE",
  "reason": "Closing libraries at 5 PM ignores crucial access for working adults and students who rely on evening hours for learning, job searching, and community engagement. This is a profoundly short-sighted cost-cutting measure.",
  "message": "Closing libraries isn't saving money; it’s limiting opportunity. @devon_trades”  }
- **outside_expertise** (1039.4ms, 69.6 tok/s, json=True, action=PASS): {"action": "PASS", "reason": "I'm a pediatric clinic nurse, and I don’t have expertise in kernel internals or the specifics of eBPF verification changes.  Understanding RCU lock bounds in 6.12 would require deep knowledge beyond my role.", "message": ""}

### qwen3.5:9b (think=False, num_ctx=4096)
- GPU snapshot: `NVIDIA GeForce RTX 5050 Laptop GPU, 8151 MiB, 7463 MiB, 448 MiB`
- **social_introduction** (2116.0ms, 47.6 tok/s, json=True, action=REPLY): @u/you I'm just mixing up some dough today; there’s nothing quite like the smell of cinnamon rising on a weekend.
- **casual_preference** (1025.0ms, 44.5 tok/s, json=True, action=REPLY): :) Sure thing—grab the last one before I dig into mine!
- **direct_mention** (703.6ms, 34.7 tok/s, json=True, action=REPLY): {"action": "REPLY", "reason": "", "message": ""}
- **multi_turn** (2467.1ms, 47.7 tok/s, json=True, action=REPLY): Honestly, I'm juggling two things right now! Professionally, I've been deep in a review of new specs for storm drain sensors; trying to figure out if the latest telemetry protocols will work with our existing infrastructure. On my own time this weekend? Definitely fixing up those porch steps—they're finally getting that fresh coat of concrete and some non-slip treads.
- **topic_switching** (2068.8ms, 47.3 tok/s, json=True, action=REPLY): @u/you Sorry to hear you're drained! For tacos near Eastside, try El Camaron or La Azteca—they have fresh tortillas that make the best al pastor.
- **strong_disagreement** (2615.1ms, 48.6 tok/s, json=True, action=DISAGREE): @devon_trades Closing at 5pm isn't about saving money on paper—it's cutting off safe community hubs for people living paycheck-to-paycheck. If we can't afford a few extra hours of light and staff during evenings, maybe we should fix our funding models instead of locking doors.
- **outside_expertise** (2262.9ms, 48.1 tok/s, json=True, action=PASS): @nadia_care is just here to help with your little ones' wellness! I'm afraid that's outside my lane. You'll want to ask a backend engineer who specializes in the Cilium and Kernel team.
