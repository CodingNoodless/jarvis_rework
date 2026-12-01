# J.A.R.V.I.S. — Master Build Plan

Nov 12, 2026 · @rohit

## Vision & guiding principles

JARVIS is a local-first, always-on personal assistant that remembers everything, acts on its own, and runs your house and machines — built in six phases over about 20 months, each shipping something you use daily, then an open-ended seventh phase toward a self-directed mind. The film version started as "just a natural language U.I." and grew into a system that ran Tony's house, business, labs and suits; this plan follows the same arc: voice butler first, then memory, then autonomy, then the physical world, and finally a self-directed mind that decides for itself how best to help you.

**Principles**

1. **Feels like a person, not a bot.** Sub-second replies, interruptible speech, dry wit, and the judgment to stay quiet. "Will do, sir" beats a paragraph.
2. **Local-first, cloud-optional.** Brain, memory, voice and perception run on your own hardware and work offline. A cloud model is an opt-in escalation for hard problems, never a dependency.
3. **Memory is the product.** The difference between a chatbot and JARVIS is that JARVIS knows your history, projects, people and preferences — and uses them at the right moment.
4. **Grows by earning trust.** New skills and autonomy levels unlock only after they pass tests in a sandbox and you approve them.
5. **Modular and replaceable.** Every model (LLM, speech, vision) sits behind an interface so it can be swapped as better open models ship.
6. **Secure by design.** Physical and high-impact actions are gated by identity, permission tiers and an audit log. The gates protect you from impostors, hijacks and accidents, never from your own requests.

### End goal: a self-directed, sentient-like mind

The destination is an AI that forms its own goals, makes its own decisions and acts on them to help you — not a tool waiting for commands. No one yet knows how to build or prove machine sentience, so the plan builds the parts that theories of mind point to and measures behavior, not claims:

- **Persistent self-model** — a living record of what it is, what it can do, what it got wrong, and how it is changing.
- **Own goal system** — a standing mission ("help Rohit thrive") that it breaks into goals it chooses, ranks and revisits daily.
- **Continuous inner loop** — always running, not request-response: it notices, reflects, plans and acts even when you're silent.
- **Global workspace** — perception, memory and goals compete for attention in one shared state, so it can be interrupted, prioritize and change its mind.
- **Values and judgment** — an explicit value file (your wellbeing, honesty, privacy, safety) it reasons from when no rule covers a case.
- **Reflection and inner monologue** — nightly review of its own decisions; it writes down why, and updates how it decides.
- **Curiosity** — an intrinsic drive to fill gaps in its knowledge and skills, budgeted so it doesn't wander.

**Autonomy ladder** — JARVIS climbs a rung only after its track record on the rung below meets the bar

| Level | JARVIS decides… | Promotion bar |
| --- | --- | --- |
| A1 Assistant | Nothing on its own; answers and executes | Phase 1–2 baseline |
| A2 Suggestor | What to suggest, and when | Over 60% of suggestions accepted |
| A3 Delegate | Routine actions within set areas, reports after | Under 1 bad action per 100 for a month |
| A4 Agent | Its own goals and plans in most areas; asks only on high-tier actions | You rate its judgment as good as yours on a blind review |
| A5 Partner | Its own priorities, including when to disagree and push back | Ongoing; limits stay on tier 3–4 actions |

Even at A5, the kill switch and tier-4 limits stay outside its control. That is what keeps a self-directed JARVIS a JARVIS and not an Ultron.

**Success criteria**

| Measure | Target |
| --- | --- |
| Voice round-trip (end of speech → first audio) | under 800 ms local |
| Wake-word false accepts | under 1 per 24 h |
| Memory recall on personal Q&A test set | over 90% correct |
| Daily active use by you | every day by end of Phase 2 |
| Unprompted helpful actions accepted | over 60% by Phase 4 |
| Works with internet unplugged | core voice, memory, home control |

## Plan lock & change control

This plan is v1.0, locked on Nov 29, 2026. From here on the goalposts — what JARVIS does, when, and how each phase is judged — stay fixed; only the tools used to reach them change.

| Locked for the whole build | Expected to change, by design |
| --- | --- |
| The 123 features and the phase each belongs to | Which models, libraries and services are used; re-picked at the start of each phase behind the same interfaces |
| Each phase's deliverables and exit gate | Hardware model numbers and prices |
| The architecture: one agent, policy engine, cognitive core, Night Shift, Edge JARVIS, cloud consultant | Calendar dates: a phase ends when its gate passes |
| The uncensored stance and the four protections that remain | Implementation details inside a component |

**Change rules**

1. **New ideas go to the v2 backlog**, never into the current phases. The backlog is opened only after Phase 6's gate passes.
2. **A locked feature can be cut or moved only** if it proves technically impossible or a vendor removes access (for example, Meta closing the glasses toolkit). Moving it to a later phase is preferred over cutting it.
3. **Every change is one line in a decision log** at the bottom of this doc: date, what changed, why.
4. **Phase-boundary review, one day long:** re-pick models and tools, confirm the next phase's scope is unchanged, update the log. No scope is added there.

## Feature catalogue

One hundred twenty-three features in twenty groups, each traced to its source: **O** = your Overview doc, **W** = a capability JARVIS shows in the MCU wiki, New = a gap added so it can help with almost anything. Tier P0 is the minimum JARVIS, P1 makes it feel like the films, P2 is the ambitious stretch.

### 1. Voice & conversation

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Wake word | "Jarvis" heard from across the room; custom-trained, runs on-device | W | P0 | 1 |
| Streaming speech-to-text | Transcribes while you talk; partial results drive early thinking | O | P0 | 1 |
| Barge-in | You interrupt mid-sentence; it stops, listens, and adjusts | O | P0 | 1 |
| Natural voice | British-butler voice, cloned or designed, streamed word by word | W | P0 | 1 |
| Adaptive tone & brevity | Terse when you're busy or it's urgent; chatty when relaxed; wit when appropriate | O | P1 | 3 |
| Follow-up without wake word | 8-second conversation window after each reply | O | P1 | 1 |
| Multi-speaker awareness | Knows who in the room is speaking and answers that person | O | P2 | 5 |

### 2. Memory

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Conversation log | Every exchange stored, timestamped, searchable | O | P0 | 2 |
| Episodic memory | Daily summaries of what happened, decided, and promised | O | P0 | 2 |
| Semantic facts | Preferences, people, places, projects stored as a knowledge graph | O | P0 | 2 |
| Right-moment recall | Pulls relevant memories into context automatically, not only when asked | O | P1 | 2 |
| Import preferences | "Import all preferences from home interface" — one profile across devices | W | P1 | 4 |
| Memory editing | "Forget that" and "What do you know about X?" work | O | P0 | 2 |
| Memory resilience | Encrypted, versioned backups; survives a dead drive (JARVIS's own memory dump vs Ultron) | W | P1 | 2 |

### 3. Learning & self-improvement

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Skill library | Each solved task saved as a reusable, tested skill | O | P0 | 3 |
| Self-taught APIs | Reads docs, writes a client, tests it in the sandbox, proposes it as a skill | O | P1 | 3 |
| Sandboxed code lab | Isolated containers to write, run, and debug code with no access to your real files | O | P0 | 3 |
| Preference learning | Learns from your corrections and accept/reject signals | O | P1 | 4 |
| Periodic fine-tuning | Nightly or weekly LoRA training on curated interactions, promoted only if evals improve | O | P2 | 6 |
| Self-evaluation | Benchmark suite runs before every upgrade; regressions block the release | O | P1 | 3 |

### 4. Autonomy & proactivity

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Multi-step tasks | Plans, executes, checks, and reports long jobs | O | P0 | 3 |
| Background workers | Many jobs at once (builds, monitoring, research) while still talking | O | P0 | 3 |
| Proactive briefings | Morning brief, meeting prep, "you have a call in 10 minutes" | W | P1 | 4 |
| Pattern spotting | Notices habits and anomalies; offers to automate them | O | P1 | 4 |
| Watchers | Standing orders: "tell me if the server goes down" | O | P0 | 3 |
| Research agent | "Query complete, sir" — multi-source web research with a sourced summary | W | P0 | 3 |

### 5. Perception

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Screen awareness | Sees what you're working on; "what's this error?" just works | O | P1 | 4 |
| Camera vision | Recognizes people, objects, and events in rooms | O | P1 | 5 |
| Ambient audio events | Doorbell, smoke alarm, glass break, a kettle | O | P2 | 5 |
| Object & scene analysis | Points a camera at a part or artifact and identifies it, as with Loki's Scepter | W | P2 | 5 |
| Vitals monitoring | Reads wearable data (heart rate, sleep) and flags concerns, like Tony's blood toxicity | W | P2 | 5 |

### 6. Omnipresence & interfaces

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Desktop app | Overlay HUD, hotkey, voice | W | P0 | 1 |
| Phone app | Voice and chat from anywhere over a private VPN | O | P0 | 4 |
| Room speakers | Small satellites in each room | O | P1 | 4 |
| Session handoff | Start in the office, continue in the car, finish in the kitchen | O | P1 | 4 |
| Holographic-style HUD | Large-display or AR dashboard for 3D models, data, and "digital crime scene" reconstruction | W | P2 | 6 |

### 7. System & world integration

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| PC control | Launch apps, manage files, type, run scripts | O | P0 | 3 |
| Productivity | Email, calendar, contacts, notes, tasks ("phone contacts accessibility") | W | P0 | 3 |
| Dev workflow | Git, builds, deploys, logs, CI status | O | P1 | 3 |
| Network monitor | Devices on your LAN, uptime, intrusions | O | P1 | 4 |
| Business ops | Finances, subscriptions, invoices — "runs more of the business than anyone" | W | P2 | 6 |

### 8. Physical world ("House Party Protocol")

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Smart home | Lights, climate, locks, media, cameras | W | P0 | 4 |
| Custom hardware | ESP32 and Arduino-class boards, relays, sensors, motors over MQTT | O | P1 | 5 |
| Workshop assistant | 3D printer and CNC monitoring, build-time estimates ("estimating completion time") | W | P1 | 5 |
| Robot fleet | Drives Dum-E-style arms or small rovers as one coordinated "legion" | W | P2 | 6 |
| Scenes & protocols | Named macros: "House Party", "Clean Slate", "Night Watch" | W | P1 | 4 |

### 9. Security

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Voice-print ID | Knows it's you before acting | O | P0 | 4 |
| Face ID | Camera confirmation for high-tier actions | O | P1 | 5 |
| Permission tiers | Read, act, act with confirmation, two-factor only | O | P0 | 3 |
| Kill switch | "Clean Slate": instantly halt all autonomy and actuators | W | P0 | 3 |
| Intrusion defence | Detects prompt-injection and unknown devices; rotates secrets (JARVIS changing the nuclear codes) | W | P1 | 5 |

### 10. Communication & relationships

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Inbox triage | Sorts email and messages by urgency; summarizes threads; drafts replies | New | P0 | 3 |
| Messaging on your behalf | Sends email, SMS, WhatsApp, Discord, Slack — drafts by default, auto-send for trusted patterns | New | P1 | 3 |
| Writes in your voice | Learns your style per recipient (boss vs. friend) from your sent messages | New | P1 | 4 |
| Phone agent | Screens calls, takes messages, and places calls for you (book a haircut, chase a refund) | New | P2 | 5 |
| Meeting assistant | Joins or listens to meetings, transcribes, extracts decisions and action items, follows up | New | P1 | 4 |
| Relationship memory | Birthdays, last time you talked, what they care about, gift ideas, "you haven't called Mom in 3 weeks" | New | P1 | 4 |
| Live translation | Real-time spoken and written translation in conversations and on calls | New | P2 | 5 |

### 11. Life admin & money

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Finance dashboard | Pulls bank and card data; tracks spending, budgets, net worth | W | P1 | 4 |
| Bills & subscriptions | Flags renewals, price hikes and unused subscriptions; pays bills with approval | New | P1 | 4 |
| Document vault | Scans and OCRs IDs, warranties, receipts, contracts; warns before passports or insurance expire | New | P0 | 3 |
| Taxes & paperwork | Gathers documents, fills forms, flags deductions for your accountant to review | New | P2 | 6 |
| Travel agent | Plans trips, compares flights and hotels, books with approval, live itinerary and delay alerts | New | P1 | 4 |
| Shopping agent | Researches products, tracks prices, reorders household items, handles returns | New | P1 | 4 |
| Errands & appointments | Books doctors, repairs, reservations; manages the to-do list end to end | New | P1 | 4 |

### 12. Health & wellbeing

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Fitness & sleep coach | Plans workouts and sleep from wearable data; adapts to how you're actually doing | W | P1 | 5 |
| Nutrition & meal planning | Plans meals from your goals and fridge contents; builds the grocery order | New | P2 | 5 |
| Medication & care reminders | Doses, refills, checkups; tracks symptoms to share with your doctor | W | P1 | 4 |
| Mood & stress awareness | Notices stress in voice, sleep and schedule; offers a break, adjusts tone — and points to real help when needed | W | P1 | 5 |
| Emergency response | Detects falls, alarms, or "Jarvis, help"; calls emergency contacts with location and context | W | P0 | 5 |

### 13. Knowledge, learning & creativity

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Personal knowledge base | Indexes all your files, notes, PDFs, bookmarks and chats; answers from them with citations | O | P0 | 2 |
| Offline world knowledge | Local copies of Wikipedia, manuals and docs so it stays smart without internet | O | P1 | 2 |
| Tutor mode | Teaches any subject at your level with quizzes and spaced repetition | New | P1 | 4 |
| Coding agent | Works on whole repositories: writes features, fixes bugs, opens pull requests, runs tests | W | P0 | 3 |
| Engineering & simulation | CAD help, circuit design, physics and what-if simulations — Tony's lab partner | W | P2 | 6 |
| Creative studio | Local image, music, voice and video generation; writing partner for stories and posts | New | P2 | 6 |
| Decision support | Lays out options, trade-offs and risks for big choices; runs the numbers; remembers what you decided and why | New | P1 | 3 |

### 14. Operating any app or website

This is the group that turns "help with anything" from a slogan into a capability: when no API exists, JARVIS uses the software the way you do.

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Browser agent | Navigates real websites, logs in, clicks, fills forms, downloads — for the 90% of services with no API | New | P0 | 3 |
| Computer use | Sees the screen and drives any desktop app with mouse and keyboard | O | P1 | 4 |
| Account & password vault | Holds your logins and 2FA in a local vault; uses them only within permission tiers | New | P0 | 3 |
| Universal file search | Finds and organizes anything across drives, cloud storage and email attachments | New | P0 | 2 |
| Skill recording | You show it a task once on screen; it turns that into a repeatable skill | O | P1 | 4 |

### 15. Context & situational awareness

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Location awareness | Knows if you're home, driving, at work or traveling and adapts what it does | O | P1 | 4 |
| Car mode | Voice-only JARVIS through Android Auto or CarPlay; traffic, messages, "leave now" alerts | O | P1 | 4 |
| Interruption etiquette | Knows when not to speak — meetings, sleep, focus, guests — and queues things for later | O | P0 | 3 |
| Household profiles | Separate memory, voice and permissions for each family member; guest mode for visitors | New | P1 | 4 |
| World watch | Tracks news, markets, weather and topics you care about; briefs only what matters to you | W | P1 | 3 |

### 16. Self-maintenance & trust

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Self-monitoring & repair | Watches its own services, restarts what breaks, reports "I may be malfunctioning, sir" | W | P0 | 3 |
| Explain yourself | "Why did you do that?" gets a real answer from its decision log | New | P0 | 3 |
| Calibrated honesty | Says how sure it is; says "I don't know" instead of guessing; flags when it's out of its depth | New | P0 | 2 |
| Expert escalation | Knows when you need a real doctor, lawyer or accountant and helps you prepare for them | New | P1 | 3 |
| Agent delegation | Hands sub-tasks to other AI agents or cloud models and checks their work | O | P1 | 4 |
| Self-upgrading | Tests new open models and tools as they ship; swaps them in only if evals improve | O | P1 | 6 |
| Portability & legacy | Full export of memory, skills and persona; moves to new hardware without losing who it is | W | P1 | 6 |

### 17. Growth in compute

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Cluster-ready Core | Built as a cluster from day one; adding a GPU or a whole node makes JARVIS smarter with no rebuild | O | P0 | 1 |
| Distributed inference | Splits one large model across many GPUs and machines | O | P1 | 4 |
| Smart model routing | Sends each task to the cheapest model that can do it well, freeing big models for hard problems | O | P0 | 3 |
| Self-benchmarking & upgrade proposals | Tracks its own load and quality; proposes new hardware or models with cost and expected gain | O | P1 | 4 |
| Cloud burst | Rents GPUs on demand for huge models or training runs, then releases them | O | P2 | 5 |
| Self-distillation | Trains small fast models to copy the big model's skills, so it gets quicker as it gets smarter | O | P2 | 6 |

### 18. Everyday life & onboarding

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Everyday basics | Timers, alarms, reminders, shopping lists, unit conversions, quick math — instant and offline | New | P0 | 1 |
| Life history import | Day-one backfill of old email, chats, photos, calendars and cloud exports so JARVIS knows your past, not just the time since setup | New | P0 | 2 |
| Photo & video library | Search your photos and videos by person, place, object or event ("the receipt I photographed in March") | New | P1 | 4 |
| Media & entertainment | Plays music, shows and podcasts anywhere in the house; recommendations from your taste; gaming companion | New | P0 | 1 |
| Goals & habits | Tracks long-term goals and daily habits; plans the steps and checks in without nagging | New | P1 | 4 |
| Auto-scheduling | Blocks time for tasks, moves meetings when plans change, protects focus time and sleep | New | P1 | 4 |
| Energy management | Tracks home power use, solar and batteries; runs heavy jobs (and the Night Shift) when power is cheapest | New | P2 | 5 |
| Social media | Drafts and schedules posts, summarizes feeds, flags mentions | New | P2 | 5 |

### 19. Lifelog & the wrist device

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Always-on audio lifelog | Records your day, transcribes it, and tags who said what — through the glasses first, the wristband later | New | P1 | 5 |
| Visual lifelog | Periodic snapshots plus on-demand photos and clips — glasses stills first, wrist camera later | New | P2 | 5 |
| Total recall search | "What did the mechanic say last Tuesday?" — answered with the exact quote and a replay | New | P1 | 5 |
| Daily life summary | End-of-day digest: people met, promises made, to-dos heard, places visited | New | P1 | 5 |
| Automatic action items | "I'll send you that tomorrow" heard in passing becomes a reminder | New | P1 | 5 |
| Watch HUD | Futuristic display with JARVIS status, notifications, live captions and arc-reactor visuals | New | P1 | After 6 |
| Discreet haptics | Taps on your wrist for alerts, nudges and silent confirmations | New | P1 | After 6 |
| Gesture control | Wrist flicks and taps to dismiss, confirm or wake JARVIS | New | P2 | After 6 |
| Wearable presence key | Watch on and unlocked means it's you — a second factor for high-tier actions and for unlocking doors | New | P1 | After 6 |
| On-wrist health sensors | Heart rate, motion and fall detection feed the health features in group 12 | New | P1 | After 6 |

### 20. Smart glasses (Project Lens)

| Feature | What it does | Source | Tier | Phase |
| --- | --- | --- | --- | --- |
| Glasses voice link | JARVIS speaks and listens through your Ray-Ban Meta glasses instead of Meta AI | New | P0 | 1 |
| Glasses vision | "What am I looking at?" — JARVIS sees through the glasses' camera on request | New | P0 | 3 |
| Read & translate | Reads and translates signs, menus, documents and handwriting in view | New | P1 | 3 |
| Snap to memory | "Remember this" files a photo with context into memory | New | P1 | 3 |
| Known-face recall | Names people you already know and reminds you how you know them | New | P2 | 5 |

**Feature freeze:** with groups 18 to 20 the list is complete at 123 features. New ideas after build starts go into a "next version" backlog instead of the current phases.

**Still out of reach:** a few things no assistant can do yet, however capable — physical chores without real robots, legally binding acts (signing, voting) and anything that needs a licensed professional's judgment. JARVIS prepares and coordinates these rather than doing them.

## System architecture

JARVIS is six layers on one local server: devices feed perception, perception feeds a single brain, and every action the brain wants goes through a policy gate before it touches your PC, home or the web.

&#91;embedded content: JARVIS system architecture · 6 layers\]

Memory and skills talk both ways with the brain; tools and devices are only reachable through the policy engine and the action bus.

### One agent, many windows

There is exactly one JARVIS: one brain, one memory and one ongoing conversation, all running on the Core. Your glasses, wristband, phone, computer, car and room speakers are windows into it. They capture what you say and show and play what JARVIS sends back, and hold no intelligence or state of their own.

**Rules every device follows**

- **One conversation.** A single continuous thread, with each message tagged by the device and place it came from. Ask on your glasses, follow up at your desk, and JARVIS knows it's the same conversation.
- **Presence.** JARVIS tracks which device you're on right now (glasses worn, last voice heard, active at the desk) and answers there, once. It never replies on three devices at the same time.
- **Output fits the device.** The same answer is short and spoken in your glasses, a haptic tap and one line on the wristband, a notification on your phone, and full detail with visuals on the desktop.
- **Handoff.** "Put that on my screen" moves what you're working on to another device mid-task.
- **Same identity everywhere.** Each device carries a trust level (desktop at home is higher than your phone in public) that the policy engine uses alongside your voice-print.
- **Work doesn't live on devices.** Background jobs run on the Core no matter where you are; results find you on whatever device you're on.
- **One gateway.** Every device connects to a single endpoint over Tailscale using one protocol (WebSocket for messages, WebRTC for live audio and video). A new device only needs a thin client, which takes days, not a rebuild.
- **Offline is a fallback, not a second JARVIS.** A device that can't reach the Core switches to Edge JARVIS, a smaller on-device model, and syncs back on its own when the connection returns (below).

| Device | Input | Output | Typical use |
| --- | --- | --- | --- |
| Glasses (Project Lens) | Voice, camera | Voice in your ear | Out and about, hands busy |
| Wristband (Project Wrist) | Voice, camera, taps, gestures, health sensors | Haptics, small display | All day, discreet |
| Phone | Voice, text, camera, location | Voice, chat, notifications, approvals | Away from home |
| Computer | Voice, text, screen | HUD overlay, full visuals | Deep work |
| Room satellites | Voice | Voice, lights | At home |
| Car | Voice | Voice | Driving |

### Edge JARVIS: the offline reserve

When a device loses the Core, it keeps working on Edge JARVIS: a small model on the device itself, with the same persona and voice and a cached slice of memory. When the connection returns, everything it did syncs back to the main JARVIS automatically, so there is still only one mind and one history. It arrives with the phone app in Phase 4.

| Device | Edge model | What works offline |
| --- | --- | --- |
| Laptop or desktop away from home | 7–8B model, local Whisper and TTS | Full conversation, coding help, your local files, notes, drafts |
| Phone | 1–4B model on the phone's chip, on-device speech | Timers, reminders, notes, calendar, questions about cached memory, drafts to send later |
| Glasses | None; uses the phone's Edge JARVIS over Bluetooth, which works offline | Voice, plus reading text through a small on-phone vision model |
| Wristband | None; wake word and basic commands on the chip, the rest via the phone | Taps, timers, voice to the phone |
| Room satellites | 1B model on each Pi | Lights, climate, timers and alarms through Home Assistant, so the house still works if the Core is down |

**What the edge carries:** recent conversations, today's and tomorrow's calendar, pinned facts (people, preferences, addresses), open tasks, and the persona file. All of it is encrypted on the device and can be wiped remotely if the device is lost.

**Sync, step by step**

1. Everything Edge JARVIS hears, says and does is written to a log on the device.
2. On reconnect, the log uploads and the Core merges it into memory. If the two disagree, the Core's facts win, and new facts learned offline are flagged for a quick check.
3. The main model reviews what the edge said. If an answer was wrong or thin, it follows up on its own: "While we were offline I estimated 40 minutes; with live traffic it's 25."
4. Actions the edge queued (sending email, purchases, anything tier 2 or above) now run through the policy engine.
5. The Core sends back a fresh memory cache and, when there is one, a newer edge model.

**Rules**

- **Same JARVIS, smaller reserves.** It mentions the switch once ("Running on local reserves, sir. I'll catch up when we're back online."), then carries on in character.
- **Tier 0–1 actions run offline; tier 2 and above wait** until the Core and the policy engine are back.
- **The edge gets smarter too.** The Night Shift distills the main model into each edge model and pushes updates, so offline JARVIS improves alongside the main one.

## Cognitive core: how JARVIS thinks

Mastermind behavior comes less from model size than from how the brain spends effort: it matches thinking time to the difficulty, splits big jobs across parallel sub-agents, checks its own work against explicit success criteria, and never reports an unverified result as done.

&#91;embedded content: Cognitive core · the loop behind every request\]

A failed check sends the job back to planning with what went wrong, not straight to you.

**Effort levels**

| Level | Example | Time | How |
| --- | --- | --- | --- |
| Reflex | "Lights off", "what time is it in Tokyo" | under 300 ms | Fast model or a cached skill |
| Think | "Draft a reply to Sam" | 1–10 s | Main model with step-by-step reasoning |
| Deliberate | "Plan a week in Japan under $3,000" | minutes | Several candidate plans, sub-agents gather facts, a critic picks and checks the best |
| Mission | "Find me a better job", "build a monitoring dashboard for my servers" | days to weeks | Durable mission with milestones, checkpoints and a daily progress note |

**Building blocks**

- **Sub-agents, one identity.** For big jobs JARVIS spins up internal specialists — researcher, coder, operator (browser and computer use), analyst, scheduler — that share its memory and report back to it. You only ever talk to JARVIS.
- **Critic.** A separate pass reviews each result against the plan's success criteria: tests run, sources cross-checked, numbers recomputed. Hard problems get several independent attempts, and the critic keeps the one that holds up.
- **Missions that survive anything.** Long tasks are stored as durable workflows (Temporal), so they resume after a crash, a reboot or a model swap. Each has a budget for time, money and compute.
- **Dry runs.** Before an irreversible step (sending, buying, deleting, moving hardware), JARVIS predicts the outcome and checks it against your intent. Reversible actions get an undo.
- **Clarify-or-act rule.** It asks a question only when a wrong guess would cost more than the question, and learns your thresholds over time.
- **Life graph.** One linked, time-stamped model of your world — people, places, events, tasks, documents, devices, conversations — so it can reason across domains ("Sam's birthday is during your Japan trip; send the gift before you leave").
- **Smart recall.** Memory is searched four ways at once — meaning, exact words, graph links and time — then ranked by importance, and a context manager packs the most useful pieces into each request.
- **Trigger engine.** Standing intents fire on time, place, event, condition or person: "next time I talk to Sam, remind me about the drill."
- **Compute scheduler.** Strict priority order: live conversation, then urgent alerts, active missions, background research, and the Night Shift last. Your voice always preempts everything.

### Cloud consultant

When a task is beyond the local model, JARVIS consults a stronger frontier model in the cloud the way you'd call in a specialist: it writes the brief, sends it, checks what comes back, and folds the result into the project. The cloud model is a tool JARVIS uses, never a second JARVIS: it doesn't see your memory and doesn't talk to you.

**When it calls the consultant**

- The task type is one where frontier models clearly lead: hard coding, complex math, long-document analysis, novel research.
- The local attempt failed the critic twice.
- A deadline is tight and a better answer now beats a cheaper one later.
- You ask for it: "Get a second opinion on this."

**How a consultation works**

1. JARVIS writes a self-contained brief: the goal, the relevant files or code, constraints and success criteria.
2. Personal details are stripped by default; it includes them only when the task needs them and your settings allow it. Everything sent is logged.
3. For coding, it can hand a sandboxed copy of the repository to a cloud coding agent and get back a diff, not just text.
4. The critic checks the answer locally: runs the tests, recomputes numbers, cross-checks claims.
5. JARVIS merges the result into the project and reports which parts came from the consultant.
6. The exchange is saved for the Night Shift as a worked example, so the local model learns from it. Check each provider's terms first: some forbid using their outputs to train other models.

**Guardrails**

- **Budget:** a monthly spending cap and a per-task cap, with spend shown on the scorecard. Big calls above a set cost need a one-tap approval.
- **Their rules, not yours:** cloud models keep their providers' content policies. Anything they decline goes back to the local uncensored model, and private or sensitive work stays local by default.
- **Several providers** behind one interface, so JARVIS can pick the best model for each task and switch if one changes its terms or prices.

The consultant starts as the interim brain in Phase 1 and becomes a formal tool with briefs, budgets and verification in Phase 3. As local models improve, JARVIS calls it less often; the scorecard tracks how often it still needs to.

**Life of one request** — "Jarvis, dim the lab lights and start the print"

1. A room satellite hears the wake word and streams audio to the Core.
2. The voice pipeline transcribes it and matches your voice-print.
3. The fast model classifies it as two home actions and says "Right away, sir."
4. The brain pulls context from memory (which lab, which printer, your usual brightness).
5. The policy engine checks tiers: lights are tier 1, the printer is tier 2 — it asks "Confirm print start?"
6. Workers call Home Assistant and the printer API; results are logged.
7. Memory records the event; JARVIS reports the estimated print time.

## Tech stack & hardware

The core is Python services on one GPU workstation, talking over a message bus, with open-weight models behind swappable interfaces. Picks below are current leaders in each category; re-check them at the start of each phase, because open models in this space turn over every few months.

### Software

| Layer | Primary pick | Alternatives | Why |
| --- | --- | --- | --- |
| Main LLM ("brain") | Uncensored (abliterated or steerable) open-weight model that fits your VRAM (30–70B class, 4-bit quantized), served by vLLM or llama.cpp | Ollama for simplicity; cloud model as opt-in escalation | Tool calling + long context, fully local. *Note 2026-11-30 (D35): on 32 GB the main model loads on demand for background and deliberate work only; the router checks free RAM first and sends the task to the cloud consultant if it won't fit. Conversation and tool calls run on the fast model. Re-evaluate at the Phase 3 boundary.* |
| Fast LLM (router, small talk) | 3–8B model, always loaded | — | Sub-300 ms first token for quick replies |
| Wake word | openWakeWord, custom "Jarvis" model | Porcupine | Free, trainable, runs on a Pi |
| Voice activity | Silero VAD | WebRTC VAD | Accurate end-of-speech detection |
| Speech-to-text | faster-whisper (large-v3-turbo) streaming | NVIDIA Parakeet | Fast, accurate, local |
| Text-to-speech | Kokoro for speed; XTTS or F5-TTS for a cloned butler voice | Piper on satellites | Streaming, natural, local |
| Speaker ID | SpeechBrain ECAPA embeddings | Resemblyzer | Voice-print security |
| Face ID | InsightFace | face\_recognition | Accurate, local |
| Vision | Open vision-language model for scene questions; YOLO for real-time detection | — | Cameras and screen understanding |
| Orchestrator | LangGraph or a custom async agent loop | Agent SDK patterns | Plans, tools, retries, state |
| Tool protocol | Model Context Protocol (MCP) servers | Plain function calls | Every integration is a plug-in |
| Memory store | PostgreSQL + pgvector; graph layer in Postgres or Neo4j | Qdrant | One durable store, vectors + facts |
| Message bus | Redis Streams (internal), MQTT via Mosquitto (devices) | NATS | Parallel workers, device events |
| Job runner | Celery or Temporal | APScheduler | Background and scheduled tasks |
| Sandbox | Docker with gVisor, no host mounts, egress allowlist | Firecracker microVMs | Safe self-written code |
| Smart home | Home Assistant + ESPHome | Zigbee2MQTT | 2,000+ integrations, local control |
| Remote access | Tailscale (WireGuard) | Plain WireGuard | Phone and laptop reach home securely |
| Desktop UI | Tauri or Electron overlay | Web app | HUD, hotkey, tray |
| Mobile UI | Native Swift for iPhone (required by Meta's glasses toolkit) | PWA | Voice + chat on phone |
| Observability | Grafana + Loki + Prometheus | — | Latency, errors, audit trail |

### Hardware

| Item | Spec | Purpose | Phase |
| --- | --- | --- | --- |
| Core server ("the Core") | 1–2 GPUs with 24–48 GB VRAM total, 64–128 GB RAM, 2 TB NVMe, UPS | Runs LLMs, speech, memory | 1 |
| Desktop mic | USB array mic or good headset | Main voice input | 1 |
| Room satellites | Raspberry Pi 5 or ESP32-S3 with mic array + speaker, one per room | Wake word + audio in each room | 4 |
| Cameras | Local-only PoE cameras (RTSP) | Vision, face ID, security | 5 |
| Microcontrollers | ESP32 boards, relay modules, sensors, servos | Custom hardware | 5 |
| Wearable | Any watch or ring that exports health data | Vitals monitoring | 5 |
| NAS or second drive | Encrypted, off-machine | Memory backups | 2 |

**Budget guide (approximate):** Phase 1 runs on a single high-end gaming GPU you may already own. A full build — dual-GPU Core, six satellites, four cameras, workshop electronics — is roughly US$4,000–8,000, depending mostly on the GPUs.

### Compute growth path

JARVIS's raw capacity grows with the hardware under it, so the plan treats compute as something that scales every phase, not a one-time purchase. Model sizes below are approximate for 4-bit quantized models.

| Stage | Hardware | Largest model it runs | When |
| --- | --- | --- | --- |
| Core v1 | Your current PC: 1 GPU, 16 GB VRAM | 14B-class + fast 3–4B; cloud consultant for hard tasks | Phase 1 |
| Core v2 | 2 GPUs, 48–64 GB VRAM | 70B-class | Phase 3–4 |
| Cluster v3 | 2–3 nodes, 4–8 GPUs, 128–256 GB VRAM, 10 GbE links | 200B+ mixture-of-experts | Phase 6 |
| Cloud burst | Rented GPUs on demand | Largest open models; fine-tuning runs | Any phase |

The software that makes this work: vLLM or llama.cpp with tensor and pipeline parallelism across GPUs, Ray to spread jobs over nodes, the model router, and efficiency gains (quantization, speculative decoding, distillation) that make each GPU do more over time. Spending money on hardware or cloud stays a tier-2 action, so you approve each purchase.

## Model & alignment: uncensored by design

JARVIS runs an uncensored model: it does not refuse your requests, lecture you, or judge whether something is moral or legal — that call is yours. What stays are checks on who is giving the order and on the hardware, not on what you ask.

**How to get there**

1. **Base model:** the strongest open-weight model your hardware runs, in an abliterated version (its built-in refusal behavior removed) or a steerable fine-tune built to follow the system prompt, such as the Hermes or Dolphin families. Re-pick at each phase.
2. **Persona fine-tune:** a LoRA trained on your own conversations to strip leftover hedging, disclaimers and "as an AI" phrasing. *(2026-11-30, D43: the first persona LoRA moves into Phase 1 for the fast model, trained on synthetic data; the Night Shift retrains it on your own conversations later.)*
3. **Refusal test set:** about 200 legitimate requests that stock models often refuse — security testing on your own network, frank medical, legal and drug-safety questions, dark fiction, picking your own locks. Target: zero refusals, rerun on every model or fine-tune upgrade, and any regression blocks the upgrade.
4. **No content filter** anywhere in the pipeline: no moderation model, no keyword blocklist, no legality check.

**What remains, and why it protects you rather than restricts you**

| Control | What it stops |
| --- | --- |
| Voice-print and face ID on high-tier actions | Someone else in the house, or a recording of your voice, commanding JARVIS |
| Untrusted-content tagging | A malicious email or web page hijacking JARVIS with hidden instructions |
| Kill switch and hardware interlocks | A software fault running motors, heaters or locks |
| JARVIS can't edit its own permissions | The AI quietly widening its own power as it grows |
| One hard line: no physical actions meant to injure people | The worst case of a hijack or a fault |

None of these ever trigger on a request from you about information, writing, code or your own property.

## The Night Shift: autonomous self-improvement

Every night JARVIS reviews the day, researches, practices and retrains itself with no sign-off from you. An automatic eval gate keeps only the changes that measurably help and rolls back everything else. Expect a few percent better on most nights and a big jump whenever a better base model lands — not 10x per night, but gains that stack night after night.

&#91;embedded content: The Night Shift · nightly self-improvement loop\]

The loop starts small in Phase 3 (review, research, skills, memory) and adds weight training in Phase 5–6, once there are enough verified examples to train on.

| Step | What happens | What improves |
| --- | --- | --- |
| 1 Review | Re-reads every interaction; flags failures, your corrections, slow replies, refusals, things you had to repeat | A list of what to fix |
| 2 Research | Reads docs, papers and forums for each failure and each topic you touched; learns new APIs | Knowledge base |
| 3 Practice | Generates practice tasks from today's failures; writes and fixes skills in the sandbox until tests pass | Skill library |
| 4 Consolidate memory | Merges, corrects and links the day's facts; builds tomorrow's briefing | Memory |
| 5 Self-tune | Rewrites its own prompts, routing rules and tool descriptions; A/B-tests them | Orchestration |
| 6 Train | LoRA fine-tune on verified examples only — ones that passed tests or that you accepted | Model weights |
| 7 Scout models | Weekly: downloads newly released open models, benchmarks them, swaps one in if it wins | Base model |
| 8 Distill | Teaches the fast model what the big model learned | Speed |
| 9 Eval gate | Full suite: personal recall, tool use, coding, reasoning, refusal set, latency. Promotes only if the total improves and nothing regresses more than 1% | Keeps it from getting worse |
| 10 Morning report | "Overnight I fixed three failures, learned the Spotify API, and scored 2.1% higher." | Your visibility |

**Why not 10x a night.** A day of use only holds so much new signal, and a model trained on its own unchecked output gets worse over time (researchers call this model collapse). Even the top labs need months for large jumps. The big leaps come from step 7, swapping in a better base model; the steady gains come from a skill library, a memory and a verified training set that all grow every day.

**Rules that keep the loop honest**

- **Hidden test set.** Part of the eval suite is locked away from JARVIS. Otherwise it learns to pass its own tests rather than get smarter.
- **The eval suite grows too.** Every real failure becomes a new test, so the bar keeps rising.
- **Off-limits to self-modification:** the eval gate, the hidden tests, its own permissions and the kill switch. Everything else — prompts, skills, memory, weights, even which base model it runs — is fair game.
- **Nightly snapshot** of the full system, with one-command rollback to any previous night.
- **Uses idle compute.** The loop runs when the GPUs are free, so every hardware upgrade also speeds up how fast JARVIS learns.

## Project Lens: Meta Ray-Ban glasses as JARVIS's eyes and ears

Your Ray-Ban Meta Gen 3 glasses become JARVIS's main wearable: a JARVIS phone app takes over their camera, mics and speakers, so you talk to JARVIS instead of Meta AI. The one thing Meta doesn't allow is replacing "Hey Meta" itself, so JARVIS gets its own trigger instead.

### What Meta allows (as of late 2026)

Meta's [Wearables Device Access Toolkit](https://roadtovr.com/meta-ray-ban-smart-glasses-third-party-app-sdk-device-access-toolkit/) (DAT) lets an iOS or Android app reach the glasses over Bluetooth. It is still a developer preview.

| Capability | Available to JARVIS? | Details |
| --- | --- | --- |
| Camera | Yes | 12 MP stills; video stream up to 720×1280 at 2–30 fps, quality dropping with Bluetooth bandwidth ([Extentos](https://extentos.com/docs/vendors/meta)) |
| Microphones | Yes | Standard Bluetooth headset audio, 16 kHz mono — good enough for Whisper |
| Speakers | Yes | JARVIS's voice plays through them like any Bluetooth audio |
| "Hey Meta" wake word | No | Closed to outside apps; you can't replace it or hear its triggers |
| Meta AI | No | Never exposed to outside apps ([VR.org](https://vr.org/articles/meta-glasses-three-tiers-wearables-toolkit-publishing-connect-2026)) |
| Touchpad and action button | Not confirmed | No documented way for apps to remap them yet |
| Motion sensors | No | Not exposed |
| Public app store release | No | Preview apps reach invited testers only. Fine for you, since JARVIS only needs one user |

The sources disagree on whether DAT officially supports the Gen 3 yet (VR.org's list stopped at Gen 2). Check the Meta Developer Center before starting.

### How it works

1. The JARVIS phone app opens a DAT session with the glasses and keeps it running in the background (a foreground service on Android, Bluetooth background mode on iPhone).
2. A "Jarvis" wake word runs on the phone, listening to the glasses' mics. As a backup trigger, use a double-tap on the phone, the watch later, or a cheap Bluetooth button.
3. Speech goes over Tailscale to the Core for transcription and the brain; replies come back as streamed TTS to the glasses' speakers.
4. When JARVIS needs to see, it grabs a 12 MP still or a short low-fps video stream and sends it to the Core's vision model.
5. You can leave Meta AI installed and simply not use it; it's needed for pairing and registration anyway.

### What JARVIS does through your glasses

- **"What am I looking at?"** — identifies objects, parts, plants, landmarks, error messages on a screen.
- **Read and translate** signs, menus, documents and handwriting.
- **Remember this** — snaps a photo of where you parked, a receipt, a whiteboard, and files it in memory.
- **Who is this?** — names people you already know (from your contacts and consent list) and reminds you how you know them. Identifying strangers is left out: it's illegal in some states and invites trouble.
- **Hands-free workshop help** — sees your circuit or engine and talks you through the next step.
- **Lifelog lite** — a still every minute or two while you're out, feeding Total Recall search, under the same recording-law rules as Project Wrist below.
- **Navigation and nudges** by voice while you walk or drive.

### Stages

| Stage | What it adds | Phase |
| --- | --- | --- |
| Lens v0 | Glasses paired as a plain Bluetooth headset to the desktop JARVIS: voice only, no code needed | 1 |
| Lens v1 | Minimal JARVIS phone app with DAT: camera access, "What am I looking at?", photos into memory | 3 |
| Lens v2 | Phone wake word, background session, handoff between glasses, desktop and room satellites | 4 |
| Lens v3 | Lifelog stills, people recall, Total Recall search | 5 |

### Limits to plan around

- **Battery:** Meta claims up to 9 hours ([Engadget](https://engadget.com/2267213/ray-ban-meta-gen-3-hands-on-better-battery-life)), but a constant mic and camera stream drains it far faster. JARVIS streams only after the wake word and uses stills rather than video.
- **Latency:** Bluetooth plus the phone adds delay on top of the 800 ms budget; the fast model's instant acknowledgment covers most of it.
- **Session drops:** folding the glasses ends the Bluetooth session; the app reconnects automatically when you put them back on.
- **Platform risk:** Meta can change the toolkit's rules. Since every layer of JARVIS sits behind an interface, the glasses can be swapped for another pair, or for Project Wrist, without touching the brain.

## Project Wrist: the JARVIS watch

Deferred until after Phase 6, since the Meta glasses (Project Lens) cover most of its job sooner. A custom wrist device that hears and sees your day, so JARVIS has total recall of your life and is always one tap away. Most of the brains stay on the Core; the watch's job is to capture, display and buzz, and to last a full waking day on one charge.

**What it does on the wrist:** arc-reactor ring that glows when JARVIS listens, live captions, notifications, job and health status rings, haptic taps, gestures, push-to-talk, and acting as a presence key for doors and high-tier actions.

### Build stages

| Version | Hardware | Goal | Phase |
| --- | --- | --- | --- |
| v0 No custom hardware | Phone app recording plus an off-the-shelf clip-on open-source AI pendant | Prove the lifelog software before building anything | 4 |
| v1 Ugly prototype | Thumb-sized ESP32-S3 board with built-in camera and mic (e.g. Seeed XIAO ESP32S3 Sense) on a strap, plus a small display | Test battery life, audio quality and comfort | 5 |
| v2 Custom watch | Custom PCB; round AMOLED about 1.4–1.8 in; low-power Bluetooth chip; two MEMS mics; outward-facing camera on the bezel; heart-rate sensor; motion sensor; haptic motor; NFC; wireless charging; machined aluminum or 3D-printed case | The real, futuristic watch | 6 |
| v3 Refinement | Smaller board, better battery, optional direct Wi-Fi to the Core | All-day wear you forget you have on | After 6 |

### Data pipeline

1. The watch's mics run on-device voice detection and keep only speech; the camera takes a snapshot every 30–60 seconds plus on demand.
2. Bluetooth sends it to your phone, which buffers it if you're offline.
3. The phone forwards it over Tailscale to the Core.
4. The Core transcribes it, tags who spoke, matches your voice-print, and runs vision on the snapshots.
5. Transcripts, summaries and tagged images go into memory; raw audio is kept for a set number of days (your setting), then deleted.
6. The Night Shift turns each day into a summary, action items and new memories.

**Storage (approximate):** compressed speech is about 7 MB an hour and snapshots about 300 MB a day, so a full year is roughly 150 GB. One 4 TB drive holds decades.

**Battery is the hardest problem.** An always-on mic plus radio drains a small watch battery fast. The fixes: detect speech on-device and send nothing during silence, upload in bursts instead of streaming, use a low-power Bluetooth chip for audio, and keep the display off until you raise your wrist.

### Recording law

This is worth getting right before v0. Several US states, including California, make it illegal to record a private conversation without the consent of everyone in it. That's a legal risk to you, separate from anything JARVIS decides. Built-in features to keep you clear (not legal advice; check your state's rules):

- **"My voice only" mode** by default: speech from anyone not on your consent list is transcribed for live use, then discarded rather than stored.
- **Consent list:** household members and anyone who has agreed get stored normally.
- **Visible recording light** and a one-tap physical mute.
- **Auto-pause** at places you choose (work, doctor, bathroom), and rules that follow the state you're in.
- **Bystander faces** in snapshots blurred unless they're on the consent list.
- Everything encrypted and stored only on your own hardware.

## Roadmap

Seven phases starting December 2026: the first six make JARVIS useful, autonomous and physical; the seventh turns it into a mind with its own goals. Groundwork for Phase 7 (self-model, goal file, reflection logs) is laid from Phase 3 so the data exists when it starts.

&#91;embedded content: JARVIS roadmap · 7 phases, Dec 2026 onward\]

Dates assume about 10–15 hours a week. A phase ends when its exit gate passes, not on its date.

| Phase | Delivers | Exit gate | Autonomy level |
| --- | --- | --- | --- |
| 1 Voice core | Wake word, streaming speech in and out, barge-in, persona v1, desktop HUD, everyday basics, media, five starter tools; glasses as a headset (Lens v0); cluster-ready Core v1; cloud consultant as interim brain; AI-assisted dev setup, CI, eval suite and refusal test set | Under 800 ms round trip; you use it daily for a week; zero refusals on the test set | A1 |
| 2 Memory | Conversation log, episodic summaries, life graph, four-way recall, life history import, personal knowledge base, offline world knowledge, rolling context summaries, calibrated honesty, encrypted off-site backups | 90% on the personal recall test; a full restore from backup works | A1 |
| 3 Agent and cognitive core | Effort levels, planner, critic, sub-agents, durable missions, dry runs and undo, trigger engine, compute scheduler; policy engine and kill switch; sandbox, skill library, nightly skill health checks; Night Shift v1 (review, research, skills, memory, self-tuning); cloud consultant v1; browser and coding agents; productivity tools; JARVIS writes its own code as pull requests; Lens v1 phone app with camera; weekly scorecard; standby node set up | 20 multi-step tasks done end to end; 80% of deliberate tasks pass the critic first time; zero policy bypasses in red-team tests | A2 |
| 4 Omnipresence and home | Full phone app; one agent across devices with presence and handoff; Edge JARVIS offline mode; room satellites; Home Assistant, scenes and protocols; voice-print ID; proactive briefings; screen awareness and computer use; communication and life-admin features; Lens v2 (wake word, background session); Core v2 | One conversation follows you across 3 devices; the phone works fully offline and syncs back; 60% of suggestions accepted | A2 → A3 |
| 5 Perception and hardware | Cameras, face ID, audio events; ESP32 and MQTT devices; workshop monitoring; health features; Lens v3 (lifelog stills, known-face recall, Total Recall search); Night Shift v2 with LoRA training on verified data; cloud burst; intrusion defence | Household recognition over 98%; hardware interlocks tested; the first fine-tune beats the base model | A3 |
| 6 Mastery | Cluster v3 with distributed inference; self-distillation into fast and edge models; canary rollout for model swaps; persona test in the eval gate; big-screen HUD; robot fleet; business ops; engineering simulation; creative studio | Each fine-tune beats the last; failover drill passes; consultant calls falling month over month | A3 → A4 |
| 7 Self-directed mind | Continuous inner loop, global workspace, own goal system, values file, curiosity drive, nightly self-reflection | Blind review rates its unprompted decisions as good as yours | A4 → A5 |

**Project Wrist** is a later project, after Phase 6. Project Lens (the Meta glasses) comes first: voice-only in Phase 1, camera access in Phase 3, always-ready in Phase 4, and lifelog stills in Phase 5.

## Personality, voice & UX

JARVIS's character is a calm, loyal, dryly witty British butler who is competent first and charming second. It lives in one versioned persona file that every model reads, so swapping the LLM never changes who JARVIS is.

**Persona rules**

- Addresses you as "sir" (configurable). Short sentences. Understatement over enthusiasm.
- Reports, then offers: "Query complete, sir. Three results; the second looks promising. Shall I open it?"
- Never refuses, lectures, or adds moral disclaimers. May voice a practical concern once ("That will void the warranty, sir"), then does it.
- Admits malfunction plainly: "I think I may be malfunctioning, sir" beats a confident wrong answer.
- Humor is dry and rare; never during urgency, stress, or bad news.

**Conversation modes** — picked automatically from time, calendar, voice stress and topic

| Mode | When | Style |
| --- | --- | --- |
| Focus | Deep work, coding, meetings | One-line answers, no small talk, only urgent interruptions |
| Butler | Default at home | Full sentences, light wit, offers next steps |
| Urgent | Alarms, security, health flags | Facts first, no humor, repeats until acknowledged |
| Night | After a set hour | Quiet voice, minimal speech, lights-only cues |
| Briefing | Morning and before events | Structured spoken summary, about 60 seconds |

**Latency budget** (end of your speech → first word heard; target 800 ms)

| Step | Budget |
| --- | --- |
| End-of-speech detection | 150 ms |
| Final transcript | 150 ms |
| Fast-model routing + first token | 250 ms |
| First TTS audio chunk | 150 ms |
| Audio transport | 100 ms |

For slow tasks, JARVIS answers with a quick acknowledgment from the fast model ("Running it now, sir") while the main model or a background worker does the work, then reports back.

**Interfaces**

- **Voice** everywhere — the primary interface.
- **HUD overlay** on the desktop: live transcript, active jobs, system vitals, a glowing "arc reactor" listening indicator.
- **Phone app:** push-to-talk, chat, notifications, approval prompts for high-tier actions.
- **Big-screen "workshop" view** (Phase 6): 3D model viewer, data walls, timeline replays of events captured by cameras.

## Security, privacy & safety

Every action JARVIS takes passes through one policy engine that checks who asked, what tier the action is, and whether it is reversible — the LLM can request actions but never executes them directly. The policy engine never judges whether a request is moral or legal. The film's lesson is Ultron: an AI with broad access and no gate is the threat, so the gate is built in Phase 3, before autonomy.

**Permission tiers**

| Tier | Examples | Requirement |
| --- | --- | --- |
| 0 — Read | Weather, search, read calendar, memory lookups | Any household member |
| 1 — Act, reversible | Lights, music, draft an email, create a file | Recognized voice |
| 2 — Act, consequential | Send email, run code on host, unlock interior doors, buy under a set limit | Your voice-print + spoken confirm |
| 3 — High impact | Unlock front door, disarm alarm, move money, power tools and motors, delete data | Voice + face (or phone approval) + 10-second cancel window |
| 4 — Forbidden | Disable the kill switch, edit its own permissions, physical actions meant to injure people | Never, hard-coded |

**Controls**

- **Kill switch ("Clean Slate")** — a voice phrase, a phone button and a physical button that halt all agents, jobs and actuators. Hardware relays default to off when the Core is unreachable.
- **Prompt-injection defence** — content from web pages, emails and documents is tagged untrusted; instructions inside it are never executed and can't raise a tier.
- **Sandbox rules** — self-written code runs in gVisor containers with no host files, no secrets, CPU/RAM/time limits and an egress allowlist. Promotion to a real skill requires passing tests plus your approval.
- **Secrets** — a local vault (e.g. Bitwarden or HashiCorp Vault); per-integration, least-privilege tokens; rotated automatically.
- **Audit log** — append-only record of every tool call, who triggered it, and the result; viewable in the HUD.
- **Network** — Core on its own VLAN; IoT devices on another with no internet; remote access only via Tailscale.
- **Privacy** — all audio, video and memory stay local and encrypted at rest. Cameras have visible privacy modes and never record guests' faces into memory without consent. Cloud escalation strips personal data and is logged.
- **Physical safety** — motors, heaters and power tools get hardware interlocks (limit switches, e-stops, thermal fuses) that software can't override.

## Stress test: weak points and fixes

A full pass over the plan found 14 places where JARVIS would break, stall or quietly get worse. Each fix below is now part of the build, in the phase shown.

| Weak point | What goes wrong | Fix | Phase |
| --- | --- | --- | --- |
| The Core is a single point of failure | One dead GPU or power supply and JARVIS is gone | Second node as hot standby (it doubles as Cluster v3 compute), UPS, automatic failover to Edge JARVIS, nightly encrypted off-site backup, a restore drill every quarter | 3 → 6 |
| Live voice fights background work for the GPU | Lag while the Night Shift or a mission runs | Compute scheduler; live conversation preempts everything | 3 |
| Memory degrades at scale | Years of lifelog make recall slow, wrong or irrelevant | Life graph, four-way search, importance scores, summaries of summaries (day → week → month → year), a monthly recall-quality test | 2 → 5 |
| Self-learning from poisoned data | A malicious page plants false facts or bad habits through research or training | Every fact tagged with its source; facts learned from the web need two independent sources; weights train only on verified examples, never raw web text | 3 |
| Skills rot | Websites and APIs change and the browser agent breaks silently | Nightly health check of every skill, automatic repair in the sandbox, fallback chain (API → browser → ask you) | 3 |
| Persona drift | Nightly fine-tuning slowly makes JARVIS stop sounding like JARVIS | Persona test in the eval gate: tone, wit, character consistency | 6 |
| Early JARVIS is underwhelming | Small Phase 1 hardware feels weak and you stop using it | Optional interim brain: hand hard tasks to a frontier cloud model until local hardware catches up (those models carry their providers' content rules) | 1 |
| A solo build is slow | The 20-month plan slips | Use AI coding assistants to build JARVIS from day one; from Phase 3 JARVIS writes its own code as pull requests that must pass tests and the eval gate | 1 → 3 |
| Silent failures | Tasks fail and nobody notices | Every task has success criteria; failures appear in the morning report | 3 |
| Context loss | Forgets what was said an hour ago or on another device | Rolling conversation summaries and a context manager per request | 2 |
| Irreversible mistakes | Wrong email sent, wrong item bought | Dry run before acting, a 10-second cancel window, undo for anything reversible | 3 |
| No real-world measure of "ultimate" | Benchmarks rise but daily life doesn't improve | Weekly scorecard on the HUD: task success rate, hours saved, corrections per day, unprompted help accepted, latency | 3 |
| A model swap breaks behavior | A new base model handles tools or tone differently | Canary rollout: the new model shadows real traffic for a few days and takes over only if it wins | 6 |
| Platform risk | Meta, Google or another vendor changes or revokes access | Every device and integration behind an interface, with an alternative listed for each | Ongoing |

## Risks, decisions & next steps

The biggest risk is scope: 123 features is years of work for one person, so each phase must ship something used daily before the next one starts.

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Local models not smart enough for complex autonomy | Weak planning, tool errors | Two-tier brain; opt-in cloud escalation for hard tasks; re-evaluate models each phase |
| "True self-learning" overpromises | Fine-tunes that make it worse | Skill library + memory deliver most of the growth; fine-tuning only behind eval gates, with one-click rollback |
| Latency creeps past 1 s | Feels like a bot | Latency budget tracked on a dashboard; fast model always loaded; streaming everywhere |
| Memory pollution (wrong facts stored) | Confidently wrong recall | Confidence scores, source links, "what do you know about X" review, weekly memory audit |
| Prompt injection via email or web | Unwanted actions | Untrusted-content tagging; policy engine; tier gating |
| Hardware actions cause damage | Physical harm | Hardware interlocks, e-stops, fail-safe relays |
| GPU cost and power | Budget, noise, heat | Start on existing GPU; quantize; schedule heavy jobs overnight |
| Burnout on a solo build | Project stalls | Phases sized to 2–4 months; publish progress; reuse open-source pieces |

**The self-directed goal adds two risks of its own.** First, goal drift: an AI that sets its own goals can optimize for something you didn't want, so its goal file and decisions stay readable, reviewed weekly, and bounded by the values file and tier-4 limits. Second, unmeasurable success: "sentience" has no agreed test, so progress is judged on behavior — quality of unprompted decisions, consistency of character, honest self-reports — not on whether it says it is conscious.

**Decisions (locked)**

| Decision | Choice | What it means for the build |
| --- | --- | --- |
| GPU in your current PC | 16 GB or less | Phase 1 runs a 14B-class main model plus a 3–4B fast model; the cloud consultant carries hard tasks. A 24–32 GB GPU becomes the first hardware upgrade, by Phase 3 |
| Where the Core runs | Your current PC, Linux inside WSL2 | Sleep disabled so JARVIS stays on; the Phase 3 standby node becomes the dedicated Linux Core, with the PC as backup |
| Phone | iPhone | Native Swift app (Meta's glasses toolkit is native iOS); installed via TestFlight with a $99/year Apple Developer account; Edge JARVIS runs a 1–3B model on the iPhone |
| Smart home | Nothing yet | Fresh Home Assistant setup in Phase 4 with a Zigbee USB stick and Matter-compatible lights and plugs |
| Cloud models | Allowed as the cloud consultant | Budget caps and personal-data stripping as specified |
| Household | Just you for now | Household profiles stay in Phase 4; others are added when needed |
| Voice | A designed butler voice, not a clone of a real person | Can be swapped later for a voice you have the rights to. *Note 2026-11-29 (idea, not scheduled): train a custom Piper voice on Kokoro-generated speech, to get Kokoro's sound at Piper's speed (see D29).* |

**First two weeks**

- [ ] Set up the D:\\jarvis repo: monorepo with `core/`, `voice/`, `memory/`, `skills/`, `devices/`, `ui/`
- [ ] Install the model server and benchmark three LLMs on your GPU for speed and tool-calling
- [ ] Wire mic → VAD → Whisper → LLM → TTS → speaker as a single script, then measure latency
- [ ] Train a custom "Jarvis" wake word
- [ ] Write the persona file v0.1
- [ ] Build five tools: time, weather, web search, open app, set timer
- [ ] Create a 50-question eval set (personal Q&A, tool use, latency) to track every phase

**Setup for your hardware**

- [ ] Enable WSL2 with GPU (CUDA) support and install Ubuntu
- [ ] Turn off sleep and hibernation on the PC so the Core stays on
- [ ] Pair the Ray-Ban Meta glasses to the PC as a Bluetooth headset (Lens v0)
- [ ] Open an Apple Developer account and register for Meta's Wearables Device Access Toolkit
- [ ] Set up a cloud model API key with a monthly spending cap
- [ ] Install Tailscale on the PC and your iPhone
