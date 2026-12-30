/* Interview page pure model — no DOM, unit-tested under node --test.
 * Mirrors the engine's server-side rules so the UI never disagrees. */

export const INTRO = 'Answer a few questions about your health in your own words, one at a time. '
  + 'Your answers become a written record that a clinician reads afterwards, so you do not have to repeat yourself at the visit.';

/* ERRATA E41: always on the page. Nobody reads the answers while they are given. */
export const EMERGENCY_LINE = 'No one reads these answers as you give them. If you need help now, call 911, '
  + 'or your local emergency number outside the United States. For thoughts of harming yourself, call or text 988.';

/* ERRATA E41: no question is waiting and the AI did not answer (every standard question was asked). */
export const NO_STANDARD_LEFT = 'The AI that asks the questions did not answer, and every standard question has been asked. '
  + 'Your answers are saved. Carry on to try again, or finish the interview.';

export const STATUS_INFO = {
  open: { label: 'Started', tone: 'run' },
  in_progress: { label: 'In progress', tone: 'run' },
  reviewed: { label: 'Awaiting review', tone: 'hold' },
  closed: { label: 'Closed', tone: 'pass' },
};

export const FINISH_LABELS = {
  user_done: 'You said you were done',
  max_turns: 'All the questions for this interview were asked',
  model_complete: 'The AI had no more questions',
  static_exhausted: 'All the standard questions were asked',
  manual: 'You ended the interview',
};

export const DEGRADE_TEXT = {
  gate: 'The AI that normally asks the questions is not available right now, so you are getting the standard written question set instead. Your answers are saved in the same way.',
  consent: 'The AI is switched off for your account, so you are getting the standard written question set. To let the AI ask follow-up questions, turn on “Let the built-in AI help read my records” under Account → Consents.',
  reply: 'The AI gave an answer that could not be used, so you are getting the standard written question set instead. Nothing was made up.',
};

export const TOPIC_PRESETS = [
  'new patient history',
  'symptom timeline',
  'family history',
  'lifestyle habits',
];

export const MAX_TURNS_CHOICES = ['6', '12', '20'];

export function statusLabel(s) { return (STATUS_INFO[s] || { label: s || '—' }).label; }
export function statusTone(s) { return (STATUS_INFO[s] || { tone: '' }).tone; }

/** Is this interview shared right now with someone who can read it? */
export function isSharedNow(allows, sessionId) {
  return (Array.isArray(allows) ? allows : []).some((g) => g && g.session_id === sessionId && g.status === 'active');
}

/* ERRATA E41: a finished interview is "Awaiting review" only while it is shared with
 * someone who can read it. `allows` is the person's own sharing (null when it could
 * not be loaded: then only what is sure is said). */
export function statusFor(sess, allows) {
  const s = sess && sess.status;
  if (s !== 'reviewed') return { label: statusLabel(s), tone: statusTone(s) };
  if (!Array.isArray(allows)) return { label: 'Finished', tone: '' };
  return isSharedNow(allows, sess.id)
    ? { label: statusLabel(s), tone: statusTone(s) }
    : { label: 'Finished, not shared', tone: '' };
}

/** The numbers to call for an emergency notice, 911 always first (as on Ask).
 *  United States numbers; the notice itself names the local emergency number. */
export function emergencyCalls(emergency) {
  const cats = Array.isArray(emergency && emergency.categories) ? emergency.categories : [];
  const out = [{ label: 'Call 911', href: 'tel:911' }];
  if (cats.includes('self_harm')) out.push({ label: 'Call or text 988', href: 'tel:988' });
  if (cats.includes('overdose')) out.push({ label: 'Poison Control 1-800-222-1222', href: 'tel:18002221222' });
  return out;
}

/* ERRATA E41: an answer or topic that reads as an emergency happening now gets its
 * notice even when the request is refused (keeping records switched off, the question
 * already answered, the interview finished). The server then answers 200 with the
 * notice and `refused` ({code, status, message}); nothing was saved. This turns such
 * a reply into the failure it stands for, with the notice on it, so the page says
 * "not saved" exactly as for any refusal and draws the notice beside it. null for
 * every other reply. */
export function refusalOf(reply) {
  const r = reply && reply.refused;
  if (!r || typeof r !== 'object') return null;
  return Object.assign(new Error(String(r.message || '')), {
    code: String(r.code || 'bad_request'), status: Number(r.status) || 400, emergency: reply.emergency || null,
  });
}

/* Two of the endings say "You": true for the person who answered, wrong for
 * the clinician reading an interview that was shared with them. */
const FINISH_LABELS_READER = {
  user_done: 'The person said they were done',
  manual: 'The person ended the interview',
};

/** forReader: the interview is someone else's, shared with this account. */
export function finishLabel(reason, forReader = false) {
  if (forReader && FINISH_LABELS_READER[reason]) return FINISH_LABELS_READER[reason];
  return FINISH_LABELS[reason] || (reason ? 'The interview was finished' : '');
}

export function degradeText(reason) { return DEGRADE_TEXT[reason] || DEGRADE_TEXT.gate; }

/* One question per turn, labelled with where it came from — never faked. */
export function sourceChip(q) {
  if (!q) return { text: '', tone: '', title: '', model: '' };
  if (q.source === 'ai') {
    // plain label; the model's name is shown beside it as "Model: …" (house style)
    return { text: 'Asked by the AI', tone: 'run', model: q.model || '',
      title: q.model ? `Model: ${q.model}` : 'BALM’s built-in AI' };
  }
  return { text: 'Standard question', tone: 'hold', model: '',
    title: 'From the standard written question set (the AI was not available)' };
}

export function canAnswer(sess) {
  return !!sess && (sess.status === 'open' || sess.status === 'in_progress');
}

export function isClinician(user) {
  return !!user && (user.role === 'clinician' || user.role === 'admin');
}

/* Notes and closing are for the person an interview was shared with, and only
 * where its owner ticked them (`shared` is what the server sent with the
 * interview; an owner's own interview has none). A role decides nothing. */
export function canReview(sess, shared) {
  return !!sess && sess.status === 'reviewed' && !!shared && !!shared.allows && shared.allows.annotate === true;
}

export function canClose(sess, shared) {
  return !!sess && sess.status === 'reviewed' && !!shared && !!shared.allows && shared.allows.close === true;
}

export function canExportShared(shared) {
  return !!shared && !!shared.allows && shared.allows.export === true;
}

export function normalizeTopic(v) {
  const t = String(v ?? '').replace(/\s+/g, ' ').trim();
  if (t.length < 3) return { ok: false, error: 'Say what the interview is about (at least 3 characters), for example “new patient history”.' };
  if (t.length > 120) return { ok: false, error: 'Keep the topic under 120 characters.' };
  return { ok: true, value: t };
}

export function caseRefValid(v) {
  return /^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$/.test(String(v ?? '').trim());
}

export function isConsentBlock(err) {
  return !!err && err.code === 'consent_required';
}

/* Failure -> one plain sentence. The server's own message (developer wording
 * such as "topic must be 3..120 chars" or "cannot move closed -> open") and
 * codes never reach the page. */
export function apiErrorText(err, fallback) {
  const plain = fallback || 'Something went wrong and nothing was changed. Please try again.';
  if (!err) return plain;
  if (isConsentBlock(err)) {
    const scope = String(err.message || '');
    const name = scope.includes('store') ? 'Keep my records in BALM'
      : scope.includes('ai_processing') ? 'Let the built-in AI help read my records' : '';
    return name
      ? `Nothing was saved. This needs your permission first: turn on “${name}” under Account → Consents, then try again.`
      : 'Nothing was saved. This needs your permission first: check Account → Consents, then try again.';
  }
  if (err.status === 401) return 'Your session has ended. Sign in again to continue.';
  if (err.status === 403) return 'The person who shared this interview did not allow that.';
  if (err.status === 404) return 'That interview is no longer here, or it is no longer shared with you.';
  if (err.status === 409) return 'This interview has already moved on, so that could not be done. Reload the page to see where it stands.';
  // ERRATA E17: a slow or cut-off answer is said as such, not blamed on reachability
  if (err.code === 'ai_timeout') return 'The AI took too long to answer. Please try again.';
  if (err.code === 'ai_truncated') return 'The AI’s answer was cut off before it finished. Please try again.';
  if (err.status === 503 || /^ai_/.test(String(err.code || ''))) {
    return 'The AI is not available right now. Please try again in a moment.';
  }
  if (err.status === 0 || err.code === 'network') return 'Could not reach BALM. Check your connection and try again.';
  return plain;
}

/* ERRATA E41: after a failed Send the page looks at the interview again before
 * saying anything, because the answer may have been saved and only the reply
 * lost. `sentId` is the question the answer was for; `fresh` the interview as it
 * stands now ({session, pending, turns}), or null when it could not be read.
 * `keep`: the typed answer is still the person's to send, into the same question. */
export function failedSendText(err, sentId, fresh) {
  const notSaved = { text: apiErrorText(err, 'Your answer was not saved. Try again.'), error: true, keep: true };
  if (!fresh) return notSaved;
  // (a finished interview still lists its unanswered question as pending: that one
  // cannot be tried again, and is told so below)
  if (canAnswer(fresh.session) && fresh.pending && fresh.pending.id === sentId) return notSaved;
  const sent = (Array.isArray(fresh.turns) ? fresh.turns : []).find((t) => t && t.id === sentId);
  if (sent && sent.answer) {
    if (err && err.status === 409 && !isConsentBlock(err)) {
      return { text: 'That question already had an answer, so this one was not saved. The page shows where the interview stands now.',
        error: false, keep: false };
    }
    return { text: 'Your answer was saved, but the reply did not reach this page. The page shows where the interview stands now.',
      error: false, keep: false };
  }
  if (!canAnswer(fresh.session)) {
    return { text: 'This interview has already finished, so the answer was not saved. The page shows where it stands now.',
      error: true, keep: false };
  }
  return notSaved;
}

/* Transcript row model: answered / unanswered marker + turn numbering. */
export function turnRow(t, i) {
  return {
    n: i + 1,
    question: (t && t.question) || '',
    answer: t && t.answer ? t.answer : null,
    source: sourceChip(t).text,
    tone: t && t.answer ? 'pass' : 'hold',
    answeredLabel: t && t.answered_at ? t.answered_at : 'not answered yet',
  };
}

export function progressText(sess, pending) {
  if (!sess) return '';
  const asked = sess.asked ?? 0;
  const answered = sess.answered ?? 0;
  const cap = sess.max_turns;
  if (pending) return `Question ${asked}${cap ? ` of up to ${cap}` : ''}`;
  return `${answered} question${answered === 1 ? '' : 's'} answered`;
}

/* The person's cases as choices for "this interview belongs to": a name to
 * pick, never an id to paste. A link to a case that is no longer listed is
 * kept as its own option so it is not silently dropped. */
export function caseChoices(cases, currentRef) {
  const out = [{ value: '', label: 'Not linked to a case' }];
  const seen = new Set();
  for (const c of Array.isArray(cases) ? cases : []) {
    if (!c || !c.id || seen.has(String(c.id)) || !caseRefValid(c.id)) continue;
    seen.add(String(c.id));
    out.push({ value: String(c.id), label: String(c.title || 'Untitled case') });
  }
  if (currentRef && !seen.has(String(currentRef))) {
    out.push({ value: String(currentRef), label: 'A case that is no longer listed' });
  }
  return out;
}

export function caseTitle(cases, ref) {
  if (!ref) return '';
  const hit = (Array.isArray(cases) ? cases : []).find((c) => c && String(c.id) === String(ref));
  return hit ? String(hit.title || 'Untitled case') : 'a case';
}

export function summaryBadges(c) {
  if (!c) return [];
  const out = [];
  if (c.sessions) out.push({ text: `${c.sessions} interview${c.sessions === 1 ? '' : 's'}`, tone: 'run' });
  const active = (c.open ?? 0) + (c.in_progress ?? 0);
  if (active) out.push({ text: `${active} in progress`, tone: 'run' });
  if (c.awaiting_review) out.push({ text: `${c.awaiting_review} waiting for a clinician`, tone: 'hold' });
  if (c.questions_answered) {
    out.push({ text: `${c.questions_answered} answer${c.questions_answered === 1 ? '' : 's'} saved`, tone: '' });
  }
  return out;
}

export function exportUrl(sid, fmt) {
  return `/api/interview/sessions/${encodeURIComponent(sid)}/export?format=${fmt === 'txt' ? 'txt' : 'json'}`;
}

/* The answer box is where a person types REAL text; Enter sends (Shift+Enter
 * keeps the newline) — keyboard-first per §7. */
export function wantsSendKey(ev) {
  return !!ev && ev.key === 'Enter' && !ev.shiftKey;
}

/* ------------------------------------------------------------------ sharing
 * One interview, one named person, for a stated time. Words only; the rules
 * themselves are the server's (balm/lanes/interview/sharing.py). */

export const SHARE_CONSENT_NAME = 'Let a clinician see my shared records';

export const SHARE_INTRO = 'Nobody else can read your interviews unless you share one. '
  + 'You choose the interview, the person and how long. You can stop at any time, and every time they look is listed here.';

export const SHARE_CONSENT_OFF = `Sharing is switched off for your account. To share an interview, turn on “${SHARE_CONSENT_NAME}” under Account → Consents. `
  + 'Turning it on shares nothing by itself.';

export const CODE_HELP = 'Ask the clinician for their BALM sharing code. It has 12 letters and numbers, like ABCD-EFGH-JKMN.';

export const MY_CODE_HELP = 'Give this code to a person who wants to share an interview with you. '
  + 'It only lets them pick you by name. It does not let anyone read anything.';

/* What the person can tick. Reading is always part of sharing. */
export const SHARE_ACTS = [
  { key: 'export', label: 'Download a copy', short: 'download a copy' },
  { key: 'annotate', label: 'Add a note for me to read', short: 'add a note' },
  { key: 'close', label: 'Mark the interview as read and close it', short: 'close it' },
];

export function dayChoices(limits) {
  const l = limits || {};
  const list = Array.isArray(l.choices) && l.choices.length ? l.choices : [1, 7, 14, 30, 90];
  const def = l.default_days || 14;
  return list.map((n) => ({
    value: String(n),
    label: n === 1 ? '1 day' : `${n} days`,
    selected: n === def,
  }));
}

/* Typed code -> its 12 characters, or a plain reason it cannot be one. */
export function normalizeShareCode(v) {
  const code = String(v ?? '').toUpperCase().replace(/[\s-]+/g, '');
  if (!code) return { ok: false, error: 'Type the sharing code the clinician gave you.' };
  if (!/^[ABCDEFGHJKMNPQRSTVWXYZ23456789]{12}$/.test(code)) {
    return { ok: false, error: 'That does not look like a sharing code. It has 12 letters and numbers, like ABCD-EFGH-JKMN.' };
  }
  return { ok: true, value: code };
}

export function allowsText(allows) {
  const a = allows || {};
  const extra = SHARE_ACTS.filter((x) => a[x.key] === true).map((x) => x.short);
  if (!extra.length) return 'Can read it';
  if (extra.length === 1) return `Can read it and ${extra[0]}`;
  return `Can read it, ${extra.slice(0, -1).join(', ')} and ${extra[extra.length - 1]}`;
}

export function personName(person) {
  return (person && person.name) || 'an account that no longer exists';
}

/* A allow the owner can still stop: in force, or on hold because the named
 * account cannot be used right now (it comes back if the account does). */
export function allowIsCurrent(g) {
  return !!g && (g.status === 'active' || g.status === 'person_unavailable');
}

/* Where one allow stands, in words. `fmt` formats a date (kit ui.fmtDate). */
export function allowStatus(g, fmt) {
  const f = typeof fmt === 'function' ? fmt : (x) => String(x || '');
  const s = g && g.status;
  if (s === 'active') return { live: true, tone: 'run', text: `Shared until ${f(g.expires)}` };
  if (s === 'revoked') return { live: false, tone: '', text: `You stopped sharing on ${f(g.ended_at)}` };
  if (s === 'replaced') return { live: false, tone: '', text: 'Replaced when you shared it again' };
  if (s === 'expired') return { live: false, tone: '', text: `Ran out on ${f(g.expires)}` };
  if (s === 'consent_off') {
    return { live: false, tone: '', text: g.ended_at ? `Ended when you turned sharing off on ${f(g.ended_at)}` : 'Ended when you turned sharing off' };
  }
  if (s === 'person_unavailable') {
    return { live: false, tone: 'hold', text: `On hold until ${f(g.expires)}: this person’s account cannot be used right now` };
  }
  return { live: false, tone: '', text: 'Ended' };
}

const LOOK_WORDS = {
  read: 'read it',
  export: 'downloaded a copy',
  annotate: 'added a note',
  close: 'closed it',
};

/* One look: who, what, which interview. */
export function lookText(look) {
  const who = (look && look.who) || 'An account that no longer exists';
  const what = LOOK_WORDS[look && look.what] || 'looked at it';
  const topic = look && look.topic ? `“${look.topic}”` : 'an interview';
  return { who, what, topic, line: `${who} ${what}: ${topic}` };
}

export function sharedBanner(shared, fmt) {
  if (!shared) return '';
  const f = typeof fmt === 'function' ? fmt : (x) => String(x || '');
  const name = (shared.member && shared.member.name) || 'Someone';
  return `${name} shared this interview with you until ${f(shared.expires)}. ${allowsText(shared.allows).replace('Can', 'You can')}. `
    + `Each time you open it, ${name} can see that you did.`;
}

export function sharingNoticeText(notice) {
  if (!notice) return '';
  return 'Sharing has changed. Until now, turning on '
    + `“${SHARE_CONSENT_NAME}” let any clinician account on this server open one of your interviews if it had the interview’s address. `
    + 'That has ended: nobody else can read your interviews now. '
    + 'To let a clinician read one, share it with that person by name under Sharing.';
}

/* Failure while sharing -> one plain sentence (never the server's wording). */
export function shareErrorText(err, fallback) {
  const plain = fallback || 'That did not work and nothing was changed. Please try again.';
  if (!err) return plain;
  if (isConsentBlock(err)) return SHARE_CONSENT_OFF;
  if (err.status === 429) return 'Too many wrong codes. Wait an hour, check the code with the clinician, and try again.';
  if (err.status === 404) return 'No clinician has that code. Check it with them and try again.';
  if (err.status === 401) return 'Your session has ended. Sign in again to continue.';
  if (err.status === 0 || err.code === 'network') return 'Could not reach BALM. Check your connection and try again.';
  return plain;
}

/* The line under a finished interview that says who can read it. */
export function sharedWithLine(allows, sessionId, fmt) {
  const live = (Array.isArray(allows) ? allows : [])
    .filter((g) => g && g.session_id === sessionId && g.status === 'active');
  if (!live.length) {
    return 'Nobody else can read this interview. To have a clinician read it, share it with them under Sharing.';
  }
  const f = typeof fmt === 'function' ? fmt : (x) => String(x || '');
  const parts = live.map((g) => `${personName(g.person)} (until ${f(g.expires)})`);
  return `Shared with ${parts.join(', ')}.`;
}
