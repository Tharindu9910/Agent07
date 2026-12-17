import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'preact/hooks';
import { issueWidgetToken, refreshWidgetToken, sendMessage, textToSpeech } from './utils/apis';
import { createSession } from './utils/session';
import { createChatSocket } from './utils/socket';
import { VOICE_ENABLED, createDictation, speakableText } from './utils/voice';
import { LAUNCHER_IMAGE } from './launcher-asset.js';

import {
  ArrowUp,
  File,
  MapPin,
  Mic,
  Minus,
  Plus,
  Sparkles,
  Stop,
  Tag,
  Volume,
  X,
} from './icons.jsx';

const WS_BASE = import.meta.env.VITE_WS_BASE;
// Speech-to-text may run on its own host; locally it shares the realtime server.
const SPEECH_WS_BASE = import.meta.env.VITE_SPEECH_WS_BASE || WS_BASE;

// Below this the panel is a full-bleed sheet; above it, a floating card.
// A phone has no room for a card with a margin on every side, and a desktop
// has no reason to be taken over by one.
const COMPACT = '(max-width: 639px)';

// Autofocusing the composer on a touch device throws up the on-screen keyboard
// before the user has read the greeting.
const FINE_POINTER = '(pointer: fine)';

const NEW_SESSION = 'Your session ended, so a new one has started.';
const STILL_ANSWERING = 'Still answering your last message. Please send that again in a moment.';

const VOICE_ERRORS = {
  blocked: 'Microphone access is blocked. Allow it in your browser to speak your message.',
  unavailable: "Voice isn't available right now. Please type your message.",
  failed: 'Voice input stopped. Please try again or type your message.',
};

const WELCOME = `Hello! 👋

I'm your virtual assistant. I can help with your account and your cards: card status, blocking a lost card, and your contact details.

What would you like to know? 😊`;

// Short labels so the row stays on two lines at 320px, with the full question
// sent on tap — the label is the affordance, the prompt is the message.
const QUICK_REPLIES = [
  { label: 'My Account', Icon: File, prompt: 'Can you help me with my account details?' },
  { label: 'Card Status', Icon: Tag, prompt: 'What is the status of my card?' },
  { label: 'Locations', Icon: MapPin, prompt: 'Where is your nearest location?' },
  { label: 'Offers', Icon: Sparkles, prompt: 'Do you have any special offers right now?' },
];

const STATUS = {
  connecting: { label: 'Connecting', dot: 'bg-amber-400' },
  online: { label: 'Online', dot: 'bg-[var(--sw-online)]' },
  offline: { label: 'Reconnecting', dot: 'bg-amber-400' },
  unavailable: { label: 'Offline', dot: 'bg-amber-400' },
};

const clock = (at) =>
  new Date(at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

const dayLabel = (at) => {
  const date = new Date(at);
  const today = new Date();
  const sameDay = date.toDateString() === today.toDateString();
  return sameDay
    ? `Today, ${clock(at)}`
    : `${date.toLocaleDateString([], { month: 'short', day: 'numeric' })}, ${clock(at)}`;
};

function useMediaQuery(query) {
  const [matches, setMatches] = useState(
    () => window.matchMedia?.(query).matches ?? false
  );

  useEffect(() => {
    const mql = window.matchMedia?.(query);
    if (!mql) return undefined;
    const sync = () => setMatches(mql.matches);
    sync();
    mql.addEventListener('change', sync);
    return () => mql.removeEventListener('change', sync);
  }, [query]);

  return matches;
}

/**
 * The visual viewport, which is what the on-screen keyboard actually shrinks.
 * `100dvh` tracks browser chrome but not the keyboard, so without this the
 * composer slides underneath it on iOS and the user types blind.
 */
function useVisualViewport(active) {
  const [box, setBox] = useState(null);

  useEffect(() => {
    const vv = window.visualViewport;
    if (!active || !vv) {
      setBox(null);
      return undefined;
    }
    const sync = () =>
      setBox({ height: Math.round(vv.height), top: Math.round(vv.offsetTop) });
    sync();
    vv.addEventListener('resize', sync);
    vv.addEventListener('scroll', sync);
    return () => {
      vv.removeEventListener('resize', sync);
      vv.removeEventListener('scroll', sync);
    };
  }, [active]);

  return box;
}

export default function App() {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState('connecting');
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const [messageList, setMessageList] = useState(() => [
    { text: WELCOME, sender: 'bot', msgId: 1, at: Date.now() },
  ]);

  const transcriptRef = useRef(null);
  const inputRef = useRef(null);
  const launcherRef = useRef(null);
  const chatRef = useRef(null);
  const dictationRef = useRef(null);
  const playerRef = useRef(null);
  const [dictation, setDictation] = useState('idle');
  const [speaking, setSpeaking] = useState(null);
  // First paint jumps; everything after it glides, so the user can see that
  // the view moved rather than wondering what changed.
  const settled = useRef(false);

  const compact = useMediaQuery(COMPACT);
  const finePointer = useMediaQuery(FINE_POINTER);
  const viewport = useVisualViewport(open && compact);

  // Scroll the transcript element, not the element into view: scrollIntoView
  // walks up every scrollable ancestor, and the widget's ancestors belong to
  // the host page — a new message would yank the customer's page around.
  //
  // Anchor on the TOP of the newest message rather than the bottom of the
  // transcript. An assistant reply routinely runs longer than the panel, and
  // pinning to the bottom drops the user at the end of a message they have not
  // read a word of. Short messages clamp to the bottom anyway, so the familiar
  // behaviour is unchanged.
  useLayoutEffect(() => {
    const el = transcriptRef.current;
    if (!el) return;

    const max = el.scrollHeight - el.clientHeight;
    const messages = el.querySelectorAll('[data-sw-msg]');
    const last = loading ? null : messages[messages.length - 1];

    let top = max;
    if (last) {
      const anchor =
        el.scrollTop +
        last.getBoundingClientRect().top -
        el.getBoundingClientRect().top -
        12;
      // A message already sitting near the top of the transcript needs no
      // scroll — nudging it would only clip the day divider above it.
      top = anchor < 48 ? 0 : Math.min(anchor, max);
    }

    if (settled.current) {
      el.scrollTo({ top, behavior: 'smooth' });
    } else {
      el.scrollTop = top;
      settled.current = true;
    }
  }, [messageList, loading, open]);

  // Keep the composer a single line until it needs more, then grow to a cap
  // rather than eating the transcript.
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 120)}px`;
  }, [message, open]);

  useEffect(() => {
    if (!open) {
      settled.current = false;
      launcherRef.current?.focus();
      return undefined;
    }
    if (finePointer) inputRef.current?.focus();

    const onKeyDown = (event) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [open, finePointer]);

  // A full-bleed sheet over a scrollable host page lets the page scroll behind
  // it on touch. Locking the body is the only thing that reliably stops that,
  // and it must be undone precisely — the host page is not ours to leave
  // broken.
  useEffect(() => {
    if (!open || !compact) return undefined;
    const { body } = document;
    const previous = body.style.overflow;
    body.style.overflow = 'hidden';
    return () => {
      body.style.overflow = previous;
    };
  }, [open, compact]);

  // One session and one socket for the life of the widget. A token refresh does
  // not reconnect: the server only checks the token when the socket signs in.
  useEffect(() => {
    const addMessage = (text, sender) =>
      setMessageList((prev) => [
        ...prev,
        { text, sender, msgId: prev.length + 1, at: Date.now() },
      ]);

    let socket = null;
    const session = createSession({
      issue: issueWidgetToken,
      refresh: refreshWidgetToken,
      // Replies are addressed to the session ID, so the socket has to move too.
      onNewSession: () => {
        addMessage(NEW_SESSION, 'system');
        socket.connect();
      },
    });
    socket = createChatSocket({
      url: `${WS_BASE}/ws`,
      getToken: session.getToken,
      renew: session.renew,
      onStatus: setStatus,
      onMessage: (text) => {
        setLoading(false);
        addMessage(text, 'bot');
      },
    });
    chatRef.current = { session, socket };
    socket.connect();

    if (VOICE_ENABLED) {
      dictationRef.current = createDictation({
        url: `${SPEECH_WS_BASE}/listen`,
        getToken: session.getToken,
        onState: setDictation,
        // Words land in the composer, not straight in the chat: the customer
        // reads what was heard before it is sent.
        onText: (text) => setMessage((prev) => (prev.trim() ? `${prev.trimEnd()} ${text}` : text)),
        onError: (kind) => addMessage(VOICE_ERRORS[kind], 'system'),
      });
    }

    const onVisible = () => {
      if (document.visibilityState === 'visible') session.getToken().catch(() => {});
    };
    document.addEventListener('visibilitychange', onVisible);

    return () => {
      document.removeEventListener('visibilitychange', onVisible);
      dictationRef.current?.cancel();
      playerRef.current?.stop();
      socket.stop();
      session.stop();
    };
  }, []);

  const send = useCallback(
    async (raw) => {
      const text = raw.trim();
      // Guard before the spinner, not after: flipping `loading` first left an
      // empty Enter press showing a typing indicator with nothing in flight.
      if (!text) return;

      setMessage('');
      setLoading(true);
      setMessageList((prev) => [
        ...prev,
        { text, sender: 'me', msgId: prev.length + 1, at: Date.now() },
      ]);

      try {
        const { session, socket } = chatRef.current;
        await session.withToken(async (token) => {
          await socket.whenOpen();
          return sendMessage(text, token);
        });
      } catch (err) {
        // 409: the previous message is still being answered, so keep the spinner.
        const busy = err.status === 409;
        if (!busy) setLoading(false);
        setMessageList((prev) => [
          ...prev,
          { text: busy ? STILL_ANSWERING : err.message, sender: 'system', msgId: prev.length + 1, at: Date.now() },
        ]);
      }
    },
    []
  );

  const toggleDictation = () => {
    const control = dictationRef.current;
    if (!control) return;
    if (dictation === 'idle') control.start();
    else if (dictation === 'listening') control.stop();
  };

  // One reply plays at a time; pressing it again stops it.
  const toggleSpeech = useCallback(async (msg) => {
    const previous = playerRef.current;
    previous?.stop();
    if (previous?.msgId === msg.msgId) return;

    const player = { msgId: msg.msgId };
    const finish = () => {
      if (playerRef.current !== player) return;
      playerRef.current = null;
      setSpeaking(null);
    };
    player.stop = finish;
    playerRef.current = player;
    setSpeaking(msg.msgId);

    try {
      const { session } = chatRef.current;
      const audio = await session.withToken((token) => textToSpeech(speakableText(msg.text), token));
      if (playerRef.current !== player) return; // stopped or replaced while loading
      const url = URL.createObjectURL(audio);
      const element = new Audio(url);
      player.stop = () => {
        element.pause();
        URL.revokeObjectURL(url);
        finish();
      };
      element.onended = player.stop;
      element.onerror = player.stop;
      await element.play();
    } catch (err) {
      if (playerRef.current !== player) return;
      player.stop();
      const text = err.status === 503 ? VOICE_ERRORS.unavailable : 'Could not read that message aloud.';
      setMessageList((prev) => [...prev, { text, sender: 'system', msgId: prev.length + 1, at: Date.now() }]);
    }
  }, []);

  const handleKeyDown = (event) => {
    // Enter sends; Shift+Enter is a newline. A composer that cannot hold a
    // paragraph forces the user to send three fragments instead of one.
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      send(message);
    }
  };

  const getFileIcon = (type) =>
    type.startsWith('image/') ? <ImageIcon /> : <File className="h-4 w-4" />;

  const canSend = message.trim().length > 0;
  const showQuickReplies = messageList.length === 1 && !loading;
  const presence = STATUS[status];

  // Inline height/offset beat the `sm:` classes only while the keyboard is up
  // on a compact screen; on desktop this is null and the classes govern.
  const sheetStyle = viewport
    ? { height: `${viewport.height}px`, top: `${viewport.top}px`, bottom: 'auto' }
    : undefined;

  return (
    <div className="pointer-events-none fixed inset-0 font-sans antialiased">
      {open && (
        <section
          role="dialog"
          aria-label="Chat with Assistant"
          style={sheetStyle}
          className="
            animate-in slide-in-from-bottom-3 zoom-in-95 fade-in pointer-events-auto absolute
            inset-0 flex flex-col overflow-hidden bg-white
            sm:inset-auto sm:right-5 sm:bottom-5
            sm:h-[min(41rem,calc(100dvh-2.5rem))] sm:w-[min(34rem,calc(100vw-2.5rem))]
            sm:rounded-[28px] sm:border sm:border-black/[0.06]
            sm:shadow-[var(--sw-panel-shadow)]
            lg:h-[min(44rem,calc(100dvh-3rem))] lg:w-[min(42.5rem,calc(100vw-3rem))]
          ">
          {/* ── Header ─────────────────────────────────────────────── */}
          <header
            className="
              z-10 flex shrink-0 items-center gap-3 border-b border-[var(--sw-line)] bg-white
              pt-[max(0.875rem,env(safe-area-inset-top))] pb-3.5
              pl-[max(1rem,env(safe-area-inset-left))] pr-[max(0.75rem,env(safe-area-inset-right))]
              sm:pt-4 sm:pl-5 sm:pr-3
            ">
            <Avatar size="lg" online={status === 'online'} />

            <div className="min-w-0 flex-1">
              <h2 className="truncate text-[17px] leading-tight font-semibold text-[var(--sw-ink)]">
                Assistant
              </h2>
              <p className="truncate text-[13px] leading-tight text-[var(--sw-muted)]">
                AI support agent
              </p>
            </div>

            {/* Hidden under ~360px, where it would push the controls off the
                edge. The avatar's presence dot still carries the state. */}
            <span
              className="hidden shrink-0 items-center gap-1.5 rounded-full bg-[var(--sw-tint)] px-2.5 py-1.5 text-[12px] font-medium text-[var(--sw-ink-soft)] min-[360px]:inline-flex"
              aria-live="polite">
              <span className={`h-1.5 w-1.5 rounded-full ${presence.dot}`} />
              {presence.label}
            </span>

            <div className="flex shrink-0 items-center">
              <IconButton label="Minimise chat" onClick={() => setOpen(false)}>
                <Minus className="h-[18px] w-[18px]" />
              </IconButton>
              <IconButton label="Close chat" onClick={() => setOpen(false)}>
                <X className="h-[18px] w-[18px]" />
              </IconButton>
            </div>
          </header>

          {/* ── Transcript ─────────────────────────────────────────── */}
          <div
            ref={transcriptRef}
            className="
              sw-scroll relative flex-1 overflow-y-auto overscroll-contain
              bg-linear-to-b from-[var(--sw-canvas)] to-white
              py-4 pl-[max(1rem,env(safe-area-inset-left))] pr-[max(1rem,env(safe-area-inset-right))]
              sm:px-5
            ">
            {/* The reference's wave sweeping out of the bottom-right corner.
                An SVG rather than a blurred disc: the curve has to stay a
                curve at 320px and at 680px, and this costs no raster bytes. */}
            {/* Flat fills rather than a <linearGradient>: Preact lowercases
                unknown JSX props, so `stopColor` reaches the DOM as the
                meaningless `stopcolor` and the gradient paints black. Two
                stacked paths give the same soft falloff with no such trap. */}
            <svg
              aria-hidden="true"
              viewBox="0 0 400 320"
              preserveAspectRatio="none"
              /* Shallower and full-width on a phone: stretched to 62% of a
                 tall sheet the same curve stops being a corner flourish and
                 starts being the background. */
              className="pointer-events-none absolute right-0 bottom-0 h-[32%] w-full sm:h-[62%] sm:w-[78%]">
              <path
                d="M400 30C320 70 268 150 208 212S74 308 0 320h400z"
                fill="#e4e9fa"
                opacity="0.55"
              />
              <path
                d="M400 108C336 140 296 196 244 242S92 316 0 320h400z"
                fill="#dbe2f8"
                opacity="0.6"
              />
            </svg>

            <div className="relative space-y-4">
              <p className="text-center text-[11px] font-medium text-[var(--sw-faint)]">
                {dayLabel(messageList[0].at)}
              </p>

              <div className="space-y-4" aria-live="polite" aria-atomic="false">
                {messageList.map((msg) => {
                  if (msg.sender === 'system') {
                    return (
                      <p
                        key={msg.msgId}
                        data-sw-msg
                        role="alert"
                        className="animate-in fade-in mx-auto w-fit max-w-[90%] rounded-full bg-rose-50 px-3.5 py-1.5 text-center text-[12px] font-medium text-rose-600">
                        {msg.text}
                      </p>
                    );
                  }

                  if (msg.sender === 'me') {
                    return (
                      <div
                        key={msg.msgId}
                        data-sw-msg
                        className="animate-in slide-in-from-bottom-2 flex justify-end">
                        <div className="max-w-[78%] min-w-0 rounded-[18px] rounded-br-md bg-linear-to-br from-[#4c7df6] to-[var(--sw-accent-strong)] px-4 py-2.5 shadow-[0_8px_18px_-10px_rgba(30,70,214,0.8)]">
                          <p className="text-[14.5px] leading-[1.6] break-words whitespace-pre-wrap text-white">
                            {msg.text}
                            <Stamp at={msg.at} tone="text-white/70" />
                          </p>

                          {msg.files?.length > 0 && (
                            <div className="mt-2 space-y-2">
                              {msg.files.map((file) => (
                                <div
                                  key={file.id}
                                  className="flex items-center gap-2 rounded-lg bg-white/20 px-3 py-2 text-white">
                                  {getFileIcon(file.type)}
                                  <p className="min-w-0 flex-1 truncate text-xs font-medium">
                                    {file.name}
                                  </p>
                                </div>
                              ))}
                            </div>
                          )}

                        </div>
                      </div>
                    );
                  }

                  const blocks = formatBotMessage(msg.text);
                  // The reference tucks the time onto the end of the last line
                  // rather than giving it a line of its own. A float does that
                  // when the line has room and drops it below when it does not
                  // — which only works if the last block is prose.
                  const inlineStamp = blocks[blocks.length - 1]?.type === 'text';

                  return (
                    <div
                      key={msg.msgId}
                      data-sw-msg
                      className="animate-in slide-in-from-bottom-2 flex items-start gap-2.5">
                      <Avatar size="sm" online />
                      <div className="min-w-0 max-w-[78%] rounded-[18px] rounded-tl-md bg-[var(--sw-bubble-bot)] px-4 py-3">
                        {blocks.map((block, blockIdx) => (
                          <div key={blockIdx}>
                            {block.type === 'text' && (
                              <p className="mb-2.5 text-[14.5px] leading-[1.6] break-words text-[var(--sw-ink-soft)] last:mb-0">
                                {Array.isArray(block.content)
                                  ? block.content.map((part, partIdx) => (
                                      <RenderPart key={partIdx} part={part} />
                                    ))
                                  : block.content}
                                {inlineStamp && blockIdx === blocks.length - 1 && (
                                  <Stamp at={msg.at} />
                                )}
                              </p>
                            )}

                            {block.type === 'list' && (
                              <div className="my-2.5 space-y-2.5">
                                {block.items.map((item, itemIdx) => (
                                  <div key={itemIdx} className="flex gap-2">
                                    {item.emoji ? (
                                      <span className="shrink-0 text-base leading-[1.5]">
                                        {item.emoji}
                                      </span>
                                    ) : (
                                      <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--sw-accent)]" />
                                    )}
                                    <div className="min-w-0 flex-1 text-[14.5px] leading-[1.6] break-words">
                                      {item.title && (
                                        <span className="font-semibold text-[var(--sw-accent-strong)]">
                                          {item.title}:{' '}
                                        </span>
                                      )}
                                      <span className="text-[var(--sw-ink-soft)]">
                                        {Array.isArray(item.desc)
                                          ? item.desc.map((part, partIdx) => (
                                              <RenderPart key={partIdx} part={part} />
                                            ))
                                          : item.desc}
                                      </span>
                                    </div>
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>
                        ))}

                        {!inlineStamp && (
                          <time className="mt-1.5 block text-right text-[11px] text-[var(--sw-faint)]">
                            {clock(msg.at)}
                          </time>
                        )}
                      </div>
                      {VOICE_ENABLED && (
                        <button
                          type="button"
                          onClick={() => toggleSpeech(msg)}
                          aria-label={speaking === msg.msgId ? 'Stop reading aloud' : 'Read aloud'}
                          aria-pressed={speaking === msg.msgId}
                          className={`mt-1 flex h-8 w-8 shrink-0 items-center justify-center self-end rounded-full transition hover:bg-[var(--sw-tint)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--sw-accent)] ${
                            speaking === msg.msgId ? 'text-[var(--sw-accent)]' : 'text-[var(--sw-faint)] hover:text-[var(--sw-ink-soft)]'
                          }`}>
                          {speaking === msg.msgId ? <Stop className="h-4 w-4" /> : <Volume className="h-4 w-4" />}
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>

              {loading && (
                <div className="animate-in fade-in flex items-center gap-2.5">
                  <Avatar size="sm" online />
                  <div className="flex items-center gap-1.5 rounded-full bg-[var(--sw-bubble-bot)] px-5 py-4">
                    <span className="sr-only">Assistant is typing</span>
                    {[0, 1, 2].map((i) => (
                      <span
                        key={i}
                        aria-hidden="true"
                        className="sw-typing-dot h-[7px] w-[7px] rounded-full bg-[#9aa3c4]"
                        style={{ animationDelay: `${i * 180}ms` }}
                      />
                    ))}
                  </div>
                </div>
              )}

              {showQuickReplies && (
                <div className="animate-in fade-in flex flex-wrap gap-2 pl-[2.625rem]">
                  {QUICK_REPLIES.map(({ label, Icon, prompt }) => (
                    <button
                      key={label}
                      type="button"
                      onClick={() => send(prompt)}
                      className="inline-flex items-center gap-2 rounded-full border border-[var(--sw-line)] bg-white px-3.5 py-2 text-[12.5px] font-medium text-[var(--sw-ink-soft)] shadow-[0_2px_6px_-3px_rgba(20,28,74,0.22)] transition hover:border-[#c8d4fb] hover:bg-[var(--sw-tint)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--sw-accent)] active:scale-[0.98]">
                      <Icon className="h-4 w-4 shrink-0 text-[var(--sw-accent)]" />
                      {label}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* ── Composer ───────────────────────────────────────────── */}
          <div
            className="
              shrink-0 bg-linear-to-b from-transparent to-white pt-2
              pb-[max(0.625rem,env(safe-area-inset-bottom))]
              pl-[max(0.75rem,env(safe-area-inset-left))] pr-[max(0.75rem,env(safe-area-inset-right))]
              sm:px-5 sm:pb-3
            ">
            {/* No rule above the composer — in the reference the input pill
                floats on the same surface as the transcript, and its own
                shadow is what lifts it off. */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                send(message);
              }}
              className="flex items-end gap-2 rounded-full border border-white bg-white p-2 shadow-[0_10px_26px_-14px_rgba(20,28,74,0.55),0_2px_6px_-4px_rgba(20,28,74,0.2)] transition focus-within:border-[#c3d1fa] focus-within:shadow-[0_0_0_4px_var(--sw-accent-ring)]">
              <button
                type="button"
                className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-[var(--sw-tint)] text-[var(--sw-muted)] transition hover:bg-[#e6eafb] hover:text-[var(--sw-ink-soft)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--sw-accent)]"
                aria-label="Attach a file">
                <Plus className="h-[18px] w-[18px]" />
              </button>

              <input type="file" multiple className="hidden" accept="image/*,.pdf,.doc,.docx,.txt" />

              <textarea
                ref={inputRef}
                rows={1}
                value={message}
                onInput={(e) => setMessage(e.currentTarget.value)}
                onKeyDown={handleKeyDown}
                placeholder="Ask me anything..."
                aria-label="Message"
                /* 16px on touch: anything smaller makes iOS Safari zoom the
                   whole host page the moment the field is focused. */
                className="sw-scroll max-h-[120px] min-w-0 flex-1 resize-none self-center bg-transparent py-2 text-[16px] leading-[1.5] text-[var(--sw-ink)] outline-none placeholder:text-[var(--sw-muted)] sm:text-[15px]"
              />

              {VOICE_ENABLED && (
                <button
                  type="button"
                  onClick={toggleDictation}
                  disabled={dictation === 'starting' || dictation === 'finishing'}
                  aria-label={dictation === 'listening' ? 'Stop speaking' : 'Speak your message'}
                  aria-pressed={dictation === 'listening'}
                  className={`relative flex h-10 w-10 shrink-0 items-center justify-center self-center rounded-full transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--sw-accent)] disabled:cursor-wait disabled:opacity-60 ${
                    dictation === 'listening'
                      ? 'bg-rose-50 text-rose-600'
                      : 'text-[var(--sw-muted)] hover:bg-[var(--sw-tint)] hover:text-[var(--sw-ink-soft)]'
                  }`}>
                  {dictation === 'listening' && (
                    <span aria-hidden="true" className="absolute inset-0 animate-ping rounded-full bg-rose-200 opacity-60" />
                  )}
                  {dictation === 'listening' ? <Stop className="relative h-[18px] w-[18px]" /> : <Mic className="h-[18px] w-[18px]" />}
                  <span className="sr-only" aria-live="polite">
                    {dictation === 'listening' ? 'Listening' : dictation === 'finishing' ? 'Finishing' : ''}
                  </span>
                </button>
              )}

              <button
                type="submit"
                disabled={!canSend}
                /* Stays the reference's solid blue rather than fading to a
                   ghost: it is the panel's one call to action. 60% is enough
                   to read as inert without the control vanishing. */
                className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-linear-to-br from-[#3c77f7] to-[var(--sw-accent-strong)] text-white shadow-[0_8px_18px_-8px_rgba(30,70,214,0.9)] transition hover:brightness-110 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--sw-accent)] active:scale-95 disabled:cursor-not-allowed disabled:opacity-80 disabled:shadow-none"
                aria-label="Send message">
                <ArrowUp className="h-5 w-5" />
              </button>
            </form>
          </div>
        </section>
      )}

      {/* ── Launcher ─────────────────────────────────────────────── */}
      {!open && (
        <button
          ref={launcherRef}
          type="button"
          onClick={() => setOpen(true)}
          aria-label="Open chat with Assistant"
          className="
            animate-in zoom-in-95 fade-in pointer-events-auto absolute
            bottom-[max(1.25rem,env(safe-area-inset-bottom))]
            right-[max(1.25rem,env(safe-area-inset-right))]
            h-14 w-14 rounded-full transition-transform duration-200
            hover:scale-105 focus-visible:outline-2 focus-visible:outline-offset-4
            focus-visible:outline-[var(--sw-accent)] active:scale-95 sm:h-16 sm:w-16
          ">
          <span
            aria-hidden="true"
            className="sw-halo absolute inset-0 rounded-full bg-[var(--sw-accent)] opacity-40 blur-md"
          />
          <img
            src={LAUNCHER_IMAGE}
            alt=""
            width="64"
            height="64"
            className="relative h-full w-full rounded-full object-contain drop-shadow-[0_8px_16px_rgba(30,70,214,0.35)]"
          />
        </button>
      )}
    </div>
  );
}

/**
 * The time, floated to the end of the last line of a bubble.
 *
 * A float takes the right edge of whichever line box it is reached on, so
 * placed after the text it lands on the last line when that line has room and
 * drops to its own line when it does not — no measuring, and it survives any
 * bubble width. The inline-block and leading keep it off the text's baseline.
 */
function Stamp({ at, tone = 'text-[var(--sw-faint)]' }) {
  return (
    <time className={`float-right ml-3 inline-block translate-y-[0.3em] text-[11px] leading-none ${tone}`}>
      {clock(at)}
    </time>
  );
}

/** Blue-to-violet disc with the assistant's initial and a presence dot. Drawn rather than imaged: it has to stay crisp at 32px, and it carries
 *  the accent gradient that the send button and links also use. */
function Avatar({ size = 'sm', online = false }) {
  const box = size === 'lg' ? 'h-11 w-11 text-[15px]' : 'h-8 w-8 text-[11px]';
  const dot = size === 'lg' ? 'h-3 w-3' : 'h-2.5 w-2.5';

  return (
    <span className="relative inline-block shrink-0">
      <span
        aria-hidden="true"
        style={{ backgroundImage: 'var(--sw-avatar)' }}
        className={`${box} flex items-center justify-center rounded-full font-semibold text-white shadow-[0_6px_14px_-6px_rgba(79,94,240,0.85)]`}>
        A
      </span>
      {online && (
        <span
          aria-hidden="true"
          className={`absolute right-0 bottom-0 ${dot} rounded-full border-2 border-white bg-[var(--sw-online)]`}
        />
      )}
    </span>
  );
}

/** 40px hit area on a 18px glyph — below 44px the header gets crowded, and
 *  these two sit at the screen edge where Fitts' law is already on our side. */
function IconButton({ label, onClick, children }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      className="flex h-10 w-10 items-center justify-center rounded-xl text-[var(--sw-muted)] transition hover:bg-[var(--sw-tint)] hover:text-[var(--sw-ink)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--sw-accent)]">
      {children}
    </button>
  );
}

function ImageIcon() {
  return (
    <svg
      className="h-4 w-4"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      viewBox="0 0 24 24"
      aria-hidden="true">
      <rect x="3" y="3" width="18" height="18" rx="2" ry="2" />
      <circle cx="8.5" cy="8.5" r="1.5" />
      <polyline points="21 15 16 10 5 21" />
    </svg>
  );
}

function formatBotMessage(text) {
  const lines = text.split('\n');
  const formatted = [];
  let currentList = [];
  let inList = false;

  // Helper to process text for bold, emails, and phone numbers
  const processTextSegments = (content) => {
    const parts = content.split(/(\*\*.*?\*\*)/g).filter(Boolean);

    return parts.flatMap((part) => {
      let isBold = false;
      let textContent = part;

      if (part.startsWith('**') && part.endsWith('**')) {
        isBold = true;
        textContent = part.slice(2, -2);
      }

      const emailRegex = /([a-zA-Z0-9._-]+@[a-zA-Z0-9._-]+\.[a-zA-Z0-9._-]+)/gi;
      const phoneRegex = /(\+?\d{1,4}[\s-]?\d{2,3}[\s-]?\d{3,4}[\s-]?\d{3,4})/g;

      const subParts = textContent
        .split(
          /([a-zA-Z0-9._-]+@[a-zA-Z0-9._-]+\.[a-zA-Z0-9._-]+|\+94\s\d{2}\s\d{3}\s\d{4})/gi
        )
        .filter(Boolean);

      return subParts.map((sub) => {
        if (sub.match(emailRegex)) {
          return { type: 'link', subType: 'email', text: sub, bold: isBold };
        } else if (sub.match(phoneRegex)) {
          return { type: 'link', subType: 'phone', text: sub, bold: isBold };
        }
        return { type: isBold ? 'bold' : 'normal', text: sub };
      });
    });
  };

  lines.forEach((line) => {
    const trimmed = line.trim();
    if (!trimmed) return;

    const startsWithEmoji = trimmed.match(/^[\u{1F300}-\u{1F9FF}]/u);
    const startsWithBullet = trimmed.match(/^[*•]/);

    if (startsWithEmoji || startsWithBullet) {
      inList = true;
      const emoji = startsWithEmoji ? startsWithEmoji[0] : '';
      const cleanedLine = trimmed.replace(/^[\u{1F300}-\u{1F9FF}\s]|^\*\s|^•\s/u, '').trim();

      const colonMatch = cleanedLine.match(/^([^:]+)::\s*(.*)/);

      if (colonMatch) {
        currentList.push({
          title: colonMatch[1].trim(),
          desc: processTextSegments(colonMatch[2].trim()),
          emoji,
        });
      } else {
        const boldMatch = cleanedLine.match(/^\*\*(.+?)\*\*:?\s*(.*)/);
        if (boldMatch) {
          currentList.push({
            title: boldMatch[1].trim(),
            desc: processTextSegments(boldMatch[2].trim()),
            emoji,
          });
        } else {
          currentList.push({
            title: '',
            desc: processTextSegments(cleanedLine),
            emoji,
          });
        }
      }
    } else {
      if (inList && currentList.length > 0) {
        formatted.push({ type: 'list', items: [...currentList] });
        currentList = [];
        inList = false;
      }
      formatted.push({ type: 'text', content: processTextSegments(trimmed) });
    }
  });

  if (currentList.length > 0) {
    formatted.push({ type: 'list', items: currentList });
  }

  return formatted;
}

const RenderPart = ({ part }) => {
  if (part.type === 'link') {
    const href =
      part.subType === 'email'
        ? `mailto:${part.text}`
        : `tel:${part.text.replace(/\s/g, '')}`;

    return (
      <a
        href={href}
        className={`text-[var(--sw-accent)] underline underline-offset-2 hover:text-[var(--sw-accent-strong)] ${
          part.bold ? 'font-semibold' : ''
        }`}>
        {part.text}
      </a>
    );
  }

  if (part.type === 'bold') {
    return <strong className="font-semibold text-[var(--sw-ink)]">{part.text}</strong>;
  }

  return <span>{part.text}</span>;
};
