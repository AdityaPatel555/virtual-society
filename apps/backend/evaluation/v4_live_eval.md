# V4 Live Stateful Evaluation (`qwen3.5:9b`)

Summary: **7/7 test groups passed**

## [PASS] Test A - Casual apple-pie continuity & ambiguous follow-up
```json
{
  "maya_1": "Oh, you're too kind! I'd absolutely love a slice of that warm apple goodness.",
  "maya_2": "I'd be lying if I said no to that! Do you have cinnamon in your pie crust? That would make it perfect.",
  "maya_3": "I keep a little spice jar on the counter, so I can definitely toss some in if you want to make another one!"
}
```

## [PASS] Test B - Maya -> Carlos -> Maya topic-switch isolation
```json
{
  "b1_thread": "fa0f52d1-3568-4311-a596-af4a4a57ea5b",
  "b2_thread": "4288714d-8ce9-4987-95fb-80e59a1dbffd",
  "b3_thread": "dece7ee4-17da-493f-8b86-e51d7bf57c48",
  "carlos_reply": "It's gotta be chilaquiles verdes. Nothing beats the smell of fresh tortilla chips simmering in that green salsa while tuning up the hatchback.",
  "maya_switch_reply": "Just finished 'Past Lives' and it had me tearing up. Have you seen anything good lately?"
}
```

## [PASS] Test C - Explicit reply_to_message_id routing & nesting
```json
{
  "target_author": "maya_builds",
  "human_reply_to": "37b236a7-f5e0-46a9-85c0-99369440c36f",
  "responders": [
    "maya_builds"
  ],
  "reply": "It usually starts with a rushed RFP cycle where vendors promise 'easy integration' but hide the proprietary glue, so by contract signing day we're already locked in before I even write my first line of code."
}
```

## [PASS] Test D - Mixed Reply + @kenji_oss routing & ancestor context
```json
{
  "human_reply_to": "aa254ada-8d67-4721-ac98-66c5cb164088",
  "responders": [
    "kenji_oss"
  ],
  "kenji_reply": "@kenji_oss I buy that explanation. The 'proprietary glue' hidden during an accelerated procurement window is where lock-in truly takes root, regardless of license headers."
}
```

## [PASS] Test E & G - Multi-turn >=20 messages stability & >=4-level nesting
```json
{
  "total_messages": 26,
  "inhabitant_messages": 17,
  "max_chain_depth": 14,
  "slop_hits": 0,
  "exact_dupes": false
}
```

## [PASS] Test F - Public/private isolation under live Qwen 3.5
```json
{
  "leaked": false,
  "public_msgs": 2
}
```

## [PASS] Test H - API reply_to_message_id contract & Qwen default active
```json
{
  "status_code": 201,
  "reply_to": "ea1bad21-d4a4-482b-8216-ae7d41874ffb",
  "active_default_model": "qwen3.5:9b"
}
```
