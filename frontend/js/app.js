const { createApp, ref, reactive, onMounted, computed, nextTick, watch } = Vue;

const API_BASE = "/api/v1";
const STREAM_DEBUG = true;

createApp({
    setup() {
        const user = ref(null);
        const isLogin = ref(true);
        const authForm = reactive({ username: "", password: "" });
        const authError = ref("");

        const conversations = ref([]);
        const loadingConversations = ref(false);
        const currentConversation = ref(null);

        const messages = ref([]);
        const loadingMessages = ref(false);
        const newMessage = ref("");
        const sendingMessage = ref(false);

        const bots = ref([]);
        const showCreateModal = ref(false);
        const createForm = reactive({
            title: "",
            type: "INDIVIDUAL",
            bot_ids: [],
        });

        const showTagModal = ref(false);
        const newTagName = ref("");
        const filterTag = ref("");
        const availableTags = computed(() => {
            const tags = new Set();
            conversations.value.forEach((c) => {
                if (c.tags) {
                    c.tags.forEach((t) => tags.add(t.name));
                }
            });
            return Array.from(tags);
        });

        const editingTitle = ref(false);
        const newTitle = ref("");
        const titleInput = ref(null);
        const messagesContainer = ref(null);

        const token = ref(localStorage.getItem("token"));
        const ws = ref(null);
        const wsConversationId = ref(null);
        const wsReady = ref(false);
        const wsIntentionalClose = ref(false);
        const wsHeartbeatTimer = ref(null);
        const wsReconnectTimer = ref(null);
        const messagePollTimer = ref(null);
        const reconnectAttempts = ref(0);
        const streamEventCounter = reactive({
            start: 0,
            chunk: 0,
            end: 0,
            error: 0,
        });

        const receivedInvites = ref([]);
        const inviteUsername = ref("");
        const selectedBotToAdd = ref(null);

        const isGroupConversation = computed(
            () => currentConversation.value && currentConversation.value.type === "GROUP"
        );
        const isOwner = computed(
            () => currentConversation.value && currentConversation.value.my_role === "OWNER"
        );
        const groupMembers = computed(() =>
            currentConversation.value && currentConversation.value.members
                ? currentConversation.value.members
                : []
        );
        const groupBots = computed(() =>
            currentConversation.value && currentConversation.value.bots
                ? currentConversation.value.bots
                : []
        );
        const availableBotsToAdd = computed(() => {
            const existingBotIds = new Set(groupBots.value.map((b) => b.id));
            return bots.value.filter((b) => !existingBotIds.has(b.id));
        });

        const api = axios.create({
            baseURL: API_BASE,
        });

        api.interceptors.request.use((config) => {
            if (token.value) {
                config.headers.Authorization = `Bearer ${token.value}`;
            }
            return config;
        });

        api.interceptors.response.use(
            (response) => response,
            (error) => {
                if (error.response && error.response.status === 401) {
                    logout();
                }
                return Promise.reject(error);
            }
        );

        const wsBase = () => {
            const proto = window.location.protocol === "https:" ? "wss" : "ws";
            const currentHost = window.location.host || "";
            const safeHost = currentHost.replace(/^0\.0\.0\.0(?=[:/]|$)/, "localhost");
            return `${proto}://${safeHost}${API_BASE}`;
        };
        const streamLog = (...args) => {
            if (STREAM_DEBUG) {
                console.info("[STREAM]", ...args);
            }
        };

        const stopPollingMessages = () => {
            if (messagePollTimer.value) {
                clearInterval(messagePollTimer.value);
                messagePollTimer.value = null;
            }
        };

        const startPollingMessages = () => {
            if (messagePollTimer.value || !currentConversation.value) return;
            streamLog("polling started", { conversationId: currentConversation.value.id });
            messagePollTimer.value = setInterval(async () => {
                if (!currentConversation.value || (ws.value && ws.value.readyState === WebSocket.OPEN)) {
                    stopPollingMessages();
                    return;
                }
                try {
                    streamLog("polling tick -> fetch messages", { conversationId: currentConversation.value.id });
                    const response = await api.get(`/conversations/${currentConversation.value.id}/messages`);
                    messages.value = response.data.map((m) => ({
                        ...m,
                        is_streaming: false,
                        stream_status: "done",
                    }));
                    scrollToBottom();
                } catch (_) {}
            }, 2000);
        };

        const clearWsTimers = () => {
            if (wsHeartbeatTimer.value) {
                clearInterval(wsHeartbeatTimer.value);
                wsHeartbeatTimer.value = null;
            }
            if (wsReconnectTimer.value) {
                clearTimeout(wsReconnectTimer.value);
                wsReconnectTimer.value = null;
            }
        };

        const closeSocket = () => {
            clearWsTimers();
            if (ws.value) {
                try {
                    wsIntentionalClose.value = true;
                    ws.value.close();
                } catch (_) {}
                ws.value = null;
            }
            wsReady.value = false;
            wsConversationId.value = null;
        };

        const waitForSocketOpen = (timeoutMs = 2000) =>
            new Promise((resolve) => {
                if (ws.value && ws.value.readyState === WebSocket.OPEN) {
                    resolve(true);
                    return;
                }
                const start = Date.now();
                const timer = setInterval(() => {
                    if (ws.value && ws.value.readyState === WebSocket.OPEN) {
                        clearInterval(timer);
                        resolve(true);
                        return;
                    }
                    if (Date.now() - start >= timeoutMs) {
                        clearInterval(timer);
                        resolve(false);
                    }
                }, 50);
            });

        const connectConversationSocket = (conversationId) => {
            if (!token.value || !conversationId) return;
            closeSocket();
            stopPollingMessages();

            const endpoint = `${wsBase()}/ws/conversations/${conversationId}?token=${encodeURIComponent(
                token.value
            )}`;
            ws.value = new WebSocket(endpoint);
            wsConversationId.value = conversationId;
            streamLog("ws connecting", { endpoint, conversationId });

            ws.value.onopen = () => {
                reconnectAttempts.value = 0;
                wsReady.value = true;
                streamLog("ws open", { conversationId });
                stopPollingMessages();
                wsHeartbeatTimer.value = setInterval(() => {
                    if (ws.value && ws.value.readyState === WebSocket.OPEN) {
                        ws.value.send("ping");
                    }
                }, 15000);
            };

            ws.value.onmessage = (event) => {
                try {
                    const payload = JSON.parse(event.data);
                    streamLog("ws message", payload.event || "unknown", payload);
                    handleSocketEvent(payload);
                } catch (err) {
                    console.error("[STREAM] ws message parse failed", err, event.data);
                }
            };

            ws.value.onclose = () => {
                clearWsTimers();
                ws.value = null;
                wsReady.value = false;
                streamLog("ws close", { conversationId });
                if (wsIntentionalClose.value) {
                    wsIntentionalClose.value = false;
                    return;
                }
                startPollingMessages();
                if (currentConversation.value && currentConversation.value.id === conversationId && token.value) {
                    reconnectAttempts.value += 1;
                    const delayMs = Math.min(1000 * reconnectAttempts.value, 5000);
                    streamLog("ws reconnect scheduled", { conversationId, delayMs, attempt: reconnectAttempts.value });
                    wsReconnectTimer.value = setTimeout(() => {
                        if (currentConversation.value && currentConversation.value.id === conversationId) {
                            connectConversationSocket(conversationId);
                        }
                    }, delayMs);
                }
            };
            ws.value.onerror = (err) => {
                wsReady.value = false;
                console.error("[STREAM] ws error", err);
                startPollingMessages();
            };
        };

        const handleSocketEvent = (payload) => {
            if (!currentConversation.value) return;
            if (payload.conversation_id !== currentConversation.value.id) return;

            if (payload.event === "user_message_created") {
                reconcileUserMessage(payload.message);
                scrollToBottom();
                return;
            }

            if (payload.event === "bot_message_start") {
                streamEventCounter.start += 1;
                const exists = messages.value.some((m) => m.id === payload.stream_id);
                if (exists) return;
                messages.value.push({
                    id: payload.stream_id,
                    conversation_id: payload.conversation_id,
                    sender_type: "BOT",
                    sender_id: payload.sender_id,
                    content: "",
                    status: "SENT",
                    created_at: payload.created_at,
                    is_streaming: true,
                    stream_status: "streaming",
                });
                scrollToBottom();
                return;
            }

            if (payload.event === "bot_message_chunk") {
                streamEventCounter.chunk += 1;
                const msg = messages.value.find((m) => m.id === payload.stream_id);
                if (msg) {
                    msg.content += payload.content || "";
                    scrollToBottom();
                }
                return;
            }

            if (payload.event === "bot_message_end") {
                streamEventCounter.end += 1;
                replaceStreamMessage(payload.stream_id, payload.message, "done");
                scrollToBottom();
                fetchConversations();
                return;
            }

            if (payload.event === "bot_message_error") {
                streamEventCounter.error += 1;
                replaceStreamMessage(payload.stream_id, payload.message, "error");
                scrollToBottom();
                return;
            }
        };

        const upsertMessage = (newMsg) => {
            const idx = messages.value.findIndex((m) => m.id === newMsg.id);
            if (idx >= 0) {
                messages.value[idx] = { ...messages.value[idx], ...newMsg };
            } else {
                messages.value.push(newMsg);
            }
        };

        const isOwnMessage = (msg) => {
            if (!msg || msg.sender_type !== "USER") return false;
            return Number(msg.sender_id) === Number(user.value?.id);
        };

        const getUserName = (userId) => {
            if (Number(userId) === Number(user.value?.id)) return user.value?.username || "我";
            const member = groupMembers.value.find((m) => Number(m.user_id) === Number(userId));
            if (member?.user?.username) return member.user.username;
            return `用户 ${userId}`;
        };

        const reconcileUserMessage = (serverMsg) => {
            const sameIdIdx = messages.value.findIndex((m) => m.id === serverMsg.id);
            if (sameIdIdx >= 0) {
                messages.value[sameIdIdx] = {
                    ...messages.value[sameIdIdx],
                    ...serverMsg,
                    is_streaming: false,
                    stream_status: "done",
                };
                return;
            }

            const tempMatch = [...messages.value]
                .map((m, idx) => ({ m, idx }))
                .reverse()
                .find(
                    ({ m }) =>
                        String(m.id).startsWith("tmp-") &&
                        m.sender_type === "USER" &&
                        m.content === serverMsg.content
                );
            if (tempMatch) {
                messages.value[tempMatch.idx] = {
                    ...serverMsg,
                    is_streaming: false,
                    stream_status: "done",
                };
                return;
            }

            messages.value.push({
                ...serverMsg,
                is_streaming: false,
                stream_status: "done",
            });
        };

        const replaceStreamMessage = (streamId, realMessage, status) => {
            const byRealIdIdx = messages.value.findIndex((m) => m.id === realMessage.id);
            const idx = messages.value.findIndex((m) => m.id === streamId);
            if (byRealIdIdx >= 0) {
                messages.value[byRealIdIdx] = {
                    ...messages.value[byRealIdIdx],
                    ...realMessage,
                    is_streaming: false,
                    stream_status: status,
                };
                if (idx >= 0 && idx !== byRealIdIdx) {
                    messages.value.splice(idx, 1);
                }
                return;
            }
            if (idx >= 0) {
                messages.value[idx] = {
                    ...realMessage,
                    is_streaming: false,
                    stream_status: status,
                };
            } else {
                messages.value.push({
                    ...realMessage,
                    is_streaming: false,
                    stream_status: status,
                });
            }
        };

        const handleAuth = async () => {
            authError.value = "";
            try {
                const endpoint = isLogin.value ? "/auth/login" : "/auth/register";
                let data;
                if (isLogin.value) {
                    const params = new URLSearchParams();
                    params.append("username", authForm.username);
                    params.append("password", authForm.password);
                    data = params;
                } else {
                    data = { username: authForm.username, password: authForm.password };
                }

                const response = await api.post(endpoint, data);
                if (isLogin.value) {
                    const accessToken = response.data.access_token;
                    localStorage.setItem("token", accessToken);
                    token.value = accessToken;
                    try {
                        const payload = JSON.parse(atob(accessToken.split(".")[1]));
                        user.value = { username: payload.sub, id: payload.uid };
                    } catch (_) {
                        user.value = { username: authForm.username };
                    }
                    await Promise.all([fetchConversations(), fetchBots(), fetchReceivedInvites()]);
                } else {
                    isLogin.value = true;
                    authError.value = "注册成功，请登录";
                    authForm.password = "";
                }
            } catch (error) {
                authError.value = error.response?.data?.detail || "操作失败";
            }
        };

        const logout = () => {
            localStorage.removeItem("token");
            token.value = null;
            user.value = null;
            conversations.value = [];
            currentConversation.value = null;
            messages.value = [];
            receivedInvites.value = [];
            closeSocket();
            stopPollingMessages();
        };

        const fetchConversations = async () => {
            if (!token.value) return;
            loadingConversations.value = true;
            try {
                const params = {};
                if (filterTag.value) params.tag = filterTag.value;
                const response = await api.get("/conversations", { params });
                conversations.value = response.data;
            } finally {
                loadingConversations.value = false;
            }
        };

        const fetchConversationDetail = async (convId) => {
            const response = await api.get(`/conversations/${convId}`);
            const detail = response.data;
            currentConversation.value = detail;
            const idx = conversations.value.findIndex((c) => c.id === convId);
            if (idx >= 0) {
                conversations.value[idx] = { ...conversations.value[idx], ...detail };
            }
        };

        const selectConversation = async (conv) => {
            editingTitle.value = false;
            currentConversation.value = conv;
            await fetchConversationDetail(conv.id);
            await fetchMessages(conv.id);
            connectConversationSocket(conv.id);
        };

        const startEditTitle = () => {
            newTitle.value = currentConversation.value.title || "";
            editingTitle.value = true;
            nextTick(() => titleInput.value?.focus());
        };

        const cancelEditTitle = () => {
            editingTitle.value = false;
        };

        const saveTitle = async () => {
            if (!newTitle.value.trim() || !currentConversation.value) return;
            const response = await api.patch(`/conversations/${currentConversation.value.id}`, {
                title: newTitle.value.trim(),
            });
            currentConversation.value = response.data;
            const idx = conversations.value.findIndex((c) => c.id === response.data.id);
            if (idx >= 0) conversations.value[idx] = response.data;
            editingTitle.value = false;
        };

        const fetchMessages = async (convId) => {
            loadingMessages.value = true;
            messages.value = [];
            try {
                const response = await api.get(`/conversations/${convId}/messages`);
                messages.value = response.data.map((m) => ({ ...m, is_streaming: false, stream_status: "done" }));
                scrollToBottom();
            } finally {
                loadingMessages.value = false;
            }
        };

        const sendMessage = async () => {
            if (!newMessage.value.trim() || !currentConversation.value) return;
            if (
                !ws.value ||
                ws.value.readyState !== WebSocket.OPEN ||
                wsConversationId.value !== currentConversation.value.id
            ) {
                connectConversationSocket(currentConversation.value.id);
                const opened = await waitForSocketOpen(2000);
                streamLog("waitForSocketOpen result", {
                    opened,
                    wsState: ws.value ? ws.value.readyState : "none",
                    conversationId: currentConversation.value.id,
                });
                if (!opened) {
                    // Keep fallback behavior (polling), but clearly report degraded mode.
                    startPollingMessages();
                }
            }
            const content = newMessage.value.trim();
            newMessage.value = "";
            sendingMessage.value = true;

            const tempId = `tmp-${Date.now()}`;
            messages.value.push({
                id: tempId,
                conversation_id: currentConversation.value.id,
                sender_type: "USER",
                sender_id: Number(user.value?.id || 0),
                content,
                status: "SENT",
                created_at: new Date().toISOString(),
                is_streaming: false,
                stream_status: "done",
            });
            scrollToBottom();

            try {
                streamLog("sendMessage http post", {
                    conversationId: currentConversation.value.id,
                    contentLen: content.length,
                });
                const response = await api.post(`/conversations/${currentConversation.value.id}/messages`, {
                    content,
                });
                reconcileUserMessage(response.data);
                messages.value = messages.value.filter((m) => m.id !== tempId || m.id === response.data.id);
                streamLog("sendMessage http returned", {
                    conversationId: currentConversation.value.id,
                    userMessageId: response.data?.id,
                    counters: { ...streamEventCounter },
                });
                if (!ws.value || ws.value.readyState !== WebSocket.OPEN) {
                    await fetchMessages(currentConversation.value.id);
                }
            } catch (error) {
                const idx = messages.value.findIndex((m) => m.id === tempId);
                if (idx >= 0) messages.value[idx].status = "FAILED";
                alert(error.response?.data?.detail || "发送失败");
            } finally {
                sendingMessage.value = false;
            }
        };

        const deleteConversation = async (id) => {
            if (!confirm("确定删除该会话吗？")) return;
            await api.delete(`/conversations/${id}`);
            conversations.value = conversations.value.filter((c) => c.id !== id);
            if (currentConversation.value?.id === id) {
                currentConversation.value = null;
                messages.value = [];
                closeSocket();
                stopPollingMessages();
            }
        };

        const fetchBots = async () => {
            const response = await api.get("/bots");
            bots.value = response.data;
        };

        const openCreateModal = async () => {
            await fetchBots();
            createForm.title = "";
            createForm.type = "INDIVIDUAL";
            createForm.bot_ids = [];
            showCreateModal.value = true;
        };

        const createConversation = async () => {
            const payload = {
                title:
                    createForm.title ||
                    (createForm.type === "INDIVIDUAL" ? "新会话" : "新群聊"),
                type: createForm.type,
                bot_ids: createForm.type === "GROUP" ? createForm.bot_ids : [],
            };
            const response = await api.post("/conversations", payload);
            conversations.value.unshift(response.data);
            showCreateModal.value = false;
            await selectConversation(response.data);
        };

        const openTagModal = () => {
            newTagName.value = "";
            showTagModal.value = true;
        };

        const addTag = async () => {
            if (!newTagName.value.trim() || !currentConversation.value) return;
            const response = await api.post(`/conversations/${currentConversation.value.id}/tags`, {
                name: newTagName.value.trim(),
            });
            if (!currentConversation.value.tags) currentConversation.value.tags = [];
            if (!currentConversation.value.tags.some((t) => t.id === response.data.id)) {
                currentConversation.value.tags.push(response.data);
            }
            newTagName.value = "";
        };

        const fetchReceivedInvites = async () => {
            if (!token.value) return;
            const response = await api.get("/invites/received");
            receivedInvites.value = response.data;
        };

        const acceptInvite = async (inviteId) => {
            await api.post(`/invites/${inviteId}/accept`);
            await Promise.all([fetchReceivedInvites(), fetchConversations()]);
        };

        const rejectInvite = async (inviteId) => {
            await api.post(`/invites/${inviteId}/reject`);
            await fetchReceivedInvites();
        };

        const sendInvite = async () => {
            if (!currentConversation.value || !inviteUsername.value.trim()) return;
            await api.post(`/conversations/${currentConversation.value.id}/invites`, {
                username: inviteUsername.value.trim(),
            });
            inviteUsername.value = "";
            alert("邀请已发送");
        };

        const removeMember = async (userId) => {
            if (!currentConversation.value) return;
            if (!confirm("确定移除该成员吗？")) return;
            await api.delete(`/conversations/${currentConversation.value.id}/members/${userId}`);
            await fetchConversationDetail(currentConversation.value.id);
        };

        const leaveCurrentGroup = async () => {
            if (!currentConversation.value || !isGroupConversation.value) return;
            if (!confirm("确定退出该群聊吗？群主退出会解散群聊。")) return;
            await api.post(`/conversations/${currentConversation.value.id}/leave`);
            const id = currentConversation.value.id;
            currentConversation.value = null;
            messages.value = [];
            conversations.value = conversations.value.filter((c) => c.id !== id);
            closeSocket();
            stopPollingMessages();
            await fetchConversations();
        };

        const addBotToGroup = async () => {
            if (!currentConversation.value || !selectedBotToAdd.value) return;
            const botId = Number(selectedBotToAdd.value);
            const exists = groupBots.value.some((b) => b.id === botId);
            if (exists) {
                alert("该机器人已在群内");
                return;
            }
            await api.post(`/conversations/${currentConversation.value.id}/bots`, {
                bot_id: botId,
            });
            selectedBotToAdd.value = null;
            await fetchConversationDetail(currentConversation.value.id);
        };

        const scrollToBottom = () => {
            nextTick(() => {
                if (messagesContainer.value) {
                    messagesContainer.value.scrollTop = messagesContainer.value.scrollHeight;
                }
            });
        };

        const formatDate = (dateStr) => {
            if (!dateStr) return "";
            const date = new Date(dateStr);
            return (
                date.toLocaleDateString() +
                " " +
                date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
            );
        };

        const formatTime = (dateStr) => {
            if (!dateStr) return "";
            const date = new Date(dateStr);
            return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
        };

        const getBotName = (botId) => {
            if (botId === 0) return "AI 助手";
            const bot = bots.value.find((b) => b.id === botId);
            return bot ? bot.name : `机器人 ${botId}`;
        };

        onMounted(async () => {
            if (token.value) {
                const payload = JSON.parse(atob(token.value.split(".")[1]));
                user.value = { username: payload.sub, id: payload.uid };
                await Promise.all([fetchConversations(), fetchBots(), fetchReceivedInvites()]);
            }
            lucide.createIcons();
        });

        watch(
            [conversations, currentConversation, messages, showCreateModal, showTagModal, editingTitle, receivedInvites],
            () => {
                nextTick(() => {
                    lucide.createIcons();
                });
            }
        );

        return {
            user,
            isLogin,
            authForm,
            authError,
            handleAuth,
            logout,
            conversations,
            loadingConversations,
            currentConversation,
            selectConversation,
            deleteConversation,
            messages,
            loadingMessages,
            newMessage,
            sendingMessage,
            sendMessage,
            messagesContainer,
            showCreateModal,
            createForm,
            openCreateModal,
            createConversation,
            bots,
            formatDate,
            formatTime,
            getBotName,
            isOwnMessage,
            getUserName,
            showTagModal,
            openTagModal,
            newTagName,
            addTag,
            filterTag,
            availableTags,
            fetchConversations,
            editingTitle,
            newTitle,
            titleInput,
            startEditTitle,
            cancelEditTitle,
            saveTitle,
            receivedInvites,
            acceptInvite,
            rejectInvite,
            inviteUsername,
            sendInvite,
            isGroupConversation,
            isOwner,
            groupMembers,
            groupBots,
            availableBotsToAdd,
            removeMember,
            leaveCurrentGroup,
            selectedBotToAdd,
            addBotToGroup,
        };
    },
}).mount("#app");
