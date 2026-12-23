// Chat view — DOM port of PromptView / ChatBubble / TypingDotsView /
// ModelPickerView from IslandViewContent.swift.
//
// Answers are rendered as Markdown (markdown.ts). A local model streams its
// answer: Rust sends `chat-delta` events with the text visible so far. The
// model name above the text field opens the picker: provider chips, then the
// models of the chosen provider, asked for only once it is picked.
import { h, svg, clear } from "./dom.js";
import { ICONS } from "./icons.js";
import { renderMarkdown } from "./markdown.js";
import { Bridge, esAgente, onEvent, pideAgente } from "../core/bridge.js";
import { activeModel, pickModel, providerDef, visibleProviders, withModel, } from "../core/providers.js";
import { Sound } from "../core/sound.js";
import { State } from "../core/state.js";
import { N_, t, tl } from "../i18n/i18n.js";
const STRINGS = {
    placeholderFirst: N_("Ask me anything…"),
    placeholderNext: N_("Continue…"),
    send: N_("Send"),
    switchModel: N_("Switch provider or model"),
    noModel: N_("Choose a model"),
    loading: N_("Loading models…"),
    noKey: N_("No API key — add it in Settings."),
    openSettings: N_("Open Settings"),
};
let nextId = 1;
function bubble(message) {
    if (message.role === "user") {
        return h("div", { class: "chat-row user" }, h("div", { class: "bubble", text: message.content }));
    }
    const reply = h("div", { class: "reply" });
    renderMarkdown(reply, message.content);
    return h("div", { class: "chat-row" }, reply);
}
function typingDots() {
    return h("div", { class: "chat-row" }, h("div", { class: "typing" }, h("i"), h("i"), h("i")));
}
/** The coloured chip showing what the question is about (a dropped file). */
function contextChip(label) {
    const chip = h("div", { class: "chip" }, h("i", { class: "chip-dot" }), h("span", { text: label }));
    requestAnimationFrame(() => chip.classList.add("settled"));
    return chip;
}
function saveSettings() {
    void Bridge.saveSettings(State.settings);
}
/** Provider chips, then the chosen provider's models — ModelPickerView. */
function buildPicker(onChange) {
    const chips = h("div", { class: "picker-chips" });
    const list = h("div", { class: "picker-list" });
    const el = h("div", { class: "picker" }, chips, h("div", { class: "picker-rule" }), list);
    /** Models already asked for, by provider; a model server is asked again each time. */
    const cache = new Map();
    let isOpen = false;
    let request = 0;
    function drawChips() {
        clear(chips);
        for (const p of visibleProviders(State.settings)) {
            const on = p.id === State.settings.chatProvider;
            const chip = h("button", { class: on ? "picker-chip on" : "picker-chip", style: `--accent:${p.accent}` }, h("i", { class: "picker-dot" }), h("span", { text: t(p.name) }));
            chip.addEventListener("click", () => {
                if (p.id === State.settings.chatProvider)
                    return;
                State.settings = { ...State.settings, chatProvider: p.id };
                saveSettings();
                Sound.play("pop");
                drawChips();
                void loadModels();
                onChange();
            });
            chips.append(chip);
        }
    }
    function status(text, withSettings = false) {
        clear(list);
        const line = h("div", { class: "picker-status", text });
        if (withSettings) {
            line.append(h("button", {
                class: "picker-link",
                text: tl(STRINGS.openSettings),
                onclick: () => void Bridge.openSettingsWindow(),
            }));
        }
        list.append(line);
    }
    function drawModels(p, models) {
        clear(list);
        const current = activeModel(State.settings);
        for (const m of models) {
            const on = m.id === current;
            const row = h("button", { class: on ? "picker-model on" : "picker-model", style: `--accent:${p.accent}`, title: m.id }, h("span", { class: "picker-model-name", text: m.label }), on ? svg(ICONS.check, 11, { stroke: 2.2 }) : null);
            row.addEventListener("click", () => {
                State.settings = withModel(State.settings, p.id, m.id);
                saveSettings();
                Sound.play("blip");
                close();
            });
            list.append(row);
        }
        list.querySelector(".picker-model.on")?.scrollIntoView({ block: "nearest" });
    }
    async function loadModels() {
        const p = providerDef(State.settings.chatProvider);
        const ticket = ++request;
        const cached = p.urlField ? undefined : cache.get(p.id);
        if (cached) {
            drawModels(p, cached);
            return;
        }
        // Nothing is asked of a provider that has no key yet.
        if (p.key && !(await Bridge.secretPresent(p.key))) {
            if (ticket === request)
                status(t(STRINGS.noKey), true);
            return;
        }
        if (ticket !== request)
            return;
        status(t(STRINGS.loading));
        try {
            const models = await Bridge.chatModels(p.id);
            if (ticket !== request)
                return;
            if (!p.urlField)
                cache.set(p.id, models);
            const keep = pickModel(p, models.map((m) => m.id), activeModel(State.settings));
            if (keep && keep !== activeModel(State.settings)) {
                State.settings = withModel(State.settings, p.id, keep);
                saveSettings();
                onChange();
            }
            drawModels(p, models);
        }
        catch (err) {
            if (ticket === request)
                status(String(err).replace(/^Error:\s*/, ""), Boolean(p.key));
        }
    }
    function open() {
        isOpen = true;
        el.classList.add("on");
        drawChips();
        onChange();
        void loadModels();
    }
    function close() {
        isOpen = false;
        request++;
        el.classList.remove("on");
        onChange();
    }
    return {
        el,
        open,
        close,
        get isOpen() {
            return isOpen;
        },
    };
}
// ── View ──────────────────────────────────────────────────────────────────────
export function buildPrompt(onHeightChange) {
    const chipRow = h("div", { class: "chip-row" });
    const log = h("div", { class: "chat-log" });
    const input = h("input", {
        type: "text",
        class: "chat-input",
        placeholder: t(STRINGS.placeholderFirst),
        spellcheck: "false",
    });
    const send = h("button", { class: "send-btn", title: tl(STRINGS.send) }, svg(ICONS.arrowUp, 11));
    const bar = h("div", { class: "chat-bar" }, input, send);
    const modelDot = h("i", { class: "model-dot" });
    const modelName = h("span", { class: "model-name" });
    const modelBtn = h("button", { class: "model-btn", title: "Modelos configurados en JARVIS", disabled: true }, modelDot, modelName);
    // Solo para los agentes: parar lo que hace o empezar de cero.
    const agentBtn = h("button", { class: "model-btn", onclick: () => {
            const foco = State.focusId;
            void pideAgente(foco, ocupado() ? "/parar" : "/nueva")
                .then(() => foco === State.focusId && refreshHistory(true))
                .catch(avisa);
        } });
    const modelRow = h("div", { class: "model-row" }, agentBtn, modelBtn);
    const body = h("div", { class: "chat-body" });
    const picker = buildPicker(() => {
        body.classList.toggle("picking", picker.isOpen);
        drawModelButton();
    });
    picker.el.hidden = true;
    body.append(chipRow, log, modelRow, bar);
    const el = h("div", { class: "view" }, h("div", { class: "card wash chat-card" }, body));
    el.querySelector(".card").style.setProperty("--wash", "rgba(99,102,241,0.5)");
    // Quién está contestando: uno ocupado no bloquea el chat de los demás.
    const enviando = new Set();
    const ocupado = () => enviando.has(State.focusId);
    const avisa = (err) => {
        State.noteMessage = String(err?.message ?? err);
        State.view = "note";
        Sound.play("error");
        State.notify();
    };
    let focoMostrado = null;
    let revision = 0;
    let renderedCount = -1;
    // A local model answers token by token: where its text so far is shown.
    let live = null;
    const refreshHistory = (force = false) => {
        if (!force && State.chatHistory.length) return Promise.resolve(State.chatHistory);
        const foco = State.focusId;
        const mia = ++revision;
        return Bridge.conversacion(foco)
            .then((rows) => {
                if (mia !== revision || foco !== State.focusId) return State.chatHistory;
                if (!Array.isArray(rows)) throw new Error("El historial de JARVIS no está disponible.");
                State.chatHistory = rows.map((row, index) => ({ id: row.id || `history-${index}`, role: row.role, content: row.content }))
                    .filter((row) => (row.role === "user" || row.role === "assistant") && row.content);
                renderedCount = -1;
                State.notify();
                onHeightChange();
                return State.chatHistory;
            });
    };
    function drawModelButton() {
        const agente = esAgente(State.focusId) ? State.focusTask : null;
        const p = providerDef(State.settings.chatProvider);
        modelDot.style.background = agente?.color ?? p.accent;
        modelName.textContent = agente?.name ?? (activeModel(State.settings) || t(STRINGS.noModel));
        modelBtn.classList.toggle("open", picker.isOpen);
        modelBtn.disabled = Boolean(agente) || ocupado();
        agentBtn.hidden = !agente || (!ocupado() && State.chatHistory.length === 0);
        agentBtn.style.display = agentBtn.hidden ? "none" : "";
        agentBtn.textContent = ocupado() ? "Parar" : "Nueva conversación";
    }
    modelBtn.addEventListener("click", () => {
        if (ocupado())
            return;
        if (picker.isOpen)
            picker.close();
        else
            picker.open();
    });
    void onEvent("chat-delta", (text) => {
        if (!ocupado() || !text)
            return; // nothing visible yet: the dots stay
        if (!live) {
            live = h("div", { class: "reply" });
            log.querySelector(".typing")?.parentElement?.remove();
            log.append(h("div", { class: "chat-row" }, live));
        }
        renderMarkdown(live, text);
        log.scrollTop = log.scrollHeight;
    });
    async function submit() {
        const query = input.value.trim();
        if (!query || ocupado())
            return;
        if (picker.isOpen)
            picker.close();
        input.value = "";
        const destino = State.focusId;
        const agente = esAgente(destino);
        enviando.add(destino);
        drawModelButton();
        Sound.play("send");
        const requestId = `notch-${Date.now()}-${nextId++}`;
        State.chatHistory.push({ id: requestId, role: "user", content: query });
        if (agente)
            State.updateTask(destino, "thinking");
        else
            State.stateOverride = "thinking";
        State.notify();
        onHeightChange();
        const file = State.droppedFile;
        const context = State.promptContext?.kind === "file" ? State.promptContext
            : State.chatHistory.length === 1 && file ? { kind: "file", name: file.name, path: file.path } : null;
        try {
            let resolvedContext = context;
            if (context?.kind === "file" && !context.content && !agente) {
                resolvedContext = await Bridge.ingestFile(context.path);
            }
            await Bridge.chatSend(query, resolvedContext, destino);
            // El archivo ya está en la conversación del agente: no se repite.
            if (agente && State.promptContext === context)
                State.droppedFile = State.promptContext = null;
            if (State.focusId === destino)
                await refreshHistory(true);
            else
                State.setPillBadge(destino, "finished");
            if (agente)
                State.updateTask(destino, "idle");
            else
                State.stateOverride = null;
            Sound.play("finish");
        }
        catch (err) {
            if (agente)
                State.updateTask(destino, "idle");
            else
                State.stateOverride = null;
            State.chatHistory = State.chatHistory.filter((entry) => entry.id !== requestId);
            renderedCount = -1;
            if (State.focusId === destino)
                avisa(err);
            else
                State.setPillBadge(destino, "error");
        }
        finally {
            enviando.delete(destino);
            live = null;
            renderedCount = -1; // the finished answer replaces the streamed one
            drawModelButton();
            State.notify();
            onHeightChange();
            input.focus();
        }
    }
    send.addEventListener("click", () => void submit());
    input.addEventListener("keydown", (e) => {
        const key = e.key;
        if (key === "Enter") {
            e.preventDefault();
            void submit();
        }
        else if (key === "Escape" && picker.isOpen) {
            e.preventDefault();
            picker.close();
        }
        e.stopPropagation(); // Escape closes the island, not the chat
    });
    return {
        el,
        sync() {
            // Otra mascota, otra conversación.
            if (State.focusId !== focoMostrado) {
                const primera = focoMostrado === null && !esAgente(State.focusId);
                focoMostrado = State.focusId;
                live = null;
                renderedCount = -1;
                if (!primera) {
                    State.chatHistory = [];
                    void refreshHistory(true).catch(avisa);
                }
            }
            const file = State.droppedFile;
            const wantChip = file?.name ?? "";
            if (chipRow.dataset.label !== wantChip) {
                chipRow.dataset.label = wantChip;
                clear(chipRow);
                if (wantChip)
                    chipRow.append(contextChip(wantChip));
            }
            const thinking = ocupado();
            const count = State.chatHistory.length + (thinking ? 0.5 : 0);
            if (count !== renderedCount && !live) {
                renderedCount = count;
                clear(log);
                for (const m of State.chatHistory)
                    log.append(bubble(m));
                if (thinking)
                    log.append(typingDots());
                log.scrollTop = log.scrollHeight;
            }
            // Leaving the chat folds the picker away.
            if (State.view !== "prompt" && picker.isOpen)
                picker.close();
            drawModelButton();
            input.placeholder = esAgente(State.focusId) ? `Habla con ${State.focusTask?.name}…`
                : t(State.chatHistory.length === 0 ? STRINGS.placeholderFirst : STRINGS.placeholderNext);
            input.disabled = ocupado();
        },
        focus() {
            input.focus();
            input.select();
            void refreshHistory();
        },
    };
}
