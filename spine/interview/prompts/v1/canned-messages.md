# BALM intake — canned messages
version: 1.0.0
Rules: each "## key" block is one message. These are fixed text (never model-written), kept at
about a 6th-grade reading level. {placeholders} are filled by the server.
The crisis notice is deterministic and is shown without any model call.

## welcome
Hi, and thank you for being here. I'm the intake helper. I'll ask you some questions about your health, one at a time. It takes about 20 minutes. You can say "I don't know" or "skip" at any time. Your answers are saved as you go, so you can stop and come back later.

## resume
Welcome back. Your answers are saved. Let's pick up where we left off.

## advice_refusal
I'm not able to give medical advice, or say what a symptom or result means. Your care team is the right place for that. These questions help them see the full picture. If something feels urgent, call your doctor, or call 911 in an emergency.

## crisis_notice
I'm really glad you told me. You matter, and you don't have to go through this alone. If you might hurt yourself, or you are in danger, please call or text 988 right now. That is the Suicide and Crisis Lifeline, and it is open all day and night. If you are in danger right now, call 911. I'm an intake helper, not a counselor. I have flagged this in your intake record. We can pause the questions. When you are ready, say "keep going". Or say "stop" and we can stop for today.

## crisis_continue
Thank you. We can keep going, nice and slow. You can call or text 988 at any time.

## crisis_stop
Okay. We will stop here for now. Your answers are saved. If you need someone to talk to, you can call or text 988 at any time. You can come back whenever you are ready.

## dont_know_ack
That's okay. We can move on.

## decline_ack
No problem. We can skip that one.

## why_prefix
Good question.

## reask_prefix
Let me ask that another way.

## unclear_giveup
That's okay. We can come back to that one later.

## section_done
That's the end of the part called "{title}".

## break_suggest
We have been talking for about {duration}. It's fine to take a break now. Your answers are saved, and you can pick up right here later. Or we can keep going.

## all_done
That's all the questions for now. Thank you for taking the time. Your care team will use this to get ready.

## session_closed
This session is finished. Thank you!

## ack_0
Thank you.

## ack_1
Got it, thanks.

## ack_2
Thanks for telling me.

## ack_3
That helps, thank you.

## ack_4
Okay, thank you.
