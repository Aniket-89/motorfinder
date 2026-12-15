// UAV Motor RAG Agent - Frontend Logic

const API_BASE = '';

// Session management
let currentSessionId = null;

// DOM Elements
const chatForm = document.getElementById('chat-form');
const chatInput = document.getElementById('chat-input');
const chatMessages = document.getElementById('chat-messages');
const sendBtn = document.getElementById('send-btn');
const providerSelect = document.getElementById('provider-select');
const apiKeyGroup = document.getElementById('api-key-group');
const apiKeyInput = document.getElementById('api-key');
const updateConfigBtn = document.getElementById('update-config');

// Stats elements
const motorCountEl = document.getElementById('motor-count');
const llmProviderEl = document.getElementById('llm-provider');
const llmModelEl = document.getElementById('llm-model');

// Initialize
document.addEventListener('DOMContentLoaded', async () => {
    await createSession();
    loadStats();
    loadConfig();
    setupEventListeners();
});

async function createSession() {
    try {
        const response = await fetch(`${API_BASE}/session`, { method: 'POST' });
        const data = await response.json();
        currentSessionId = data.session_id;
        console.log('Session created:', currentSessionId);
    } catch (error) {
        console.error('Failed to create session:', error);
    }
}

async function clearSession() {
    if (currentSessionId) {
        try {
            await fetch(`${API_BASE}/session/${currentSessionId}`, { method: 'DELETE' });
            await createSession();
            chatMessages.innerHTML = '';
            console.log('Session cleared');
        } catch (error) {
            console.error('Failed to clear session:', error);
        }
    }
}

function setupEventListeners() {
    // Chat form submit
    chatForm.addEventListener('submit', handleSubmit);

    // Provider select change
    providerSelect.addEventListener('change', (e) => {
        apiKeyGroup.style.display = e.target.value === 'openai' ? 'block' : 'none';
    });

    // Update config button
    updateConfigBtn.addEventListener('click', updateConfig);

    // Example query chips
    document.querySelectorAll('.query-chip').forEach(chip => {
        chip.addEventListener('click', () => {
            const query = chip.dataset.query;
            chatInput.value = query;
            chatInput.focus();
        });
    });

    // Enter to submit
    chatInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            chatForm.dispatchEvent(new Event('submit'));
        }
    });
}

async function loadStats() {
    try {
        const response = await fetch(`${API_BASE}/stats`);
        const stats = await response.json();

        motorCountEl.textContent = stats.total_motors;
        llmProviderEl.textContent = stats.llm_provider;
        llmModelEl.textContent = stats.llm_model;
    } catch (error) {
        console.error('Failed to load stats:', error);
    }
}

async function loadConfig() {
    try {
        const response = await fetch(`${API_BASE}/config`);
        const config = await response.json();

        providerSelect.value = config.provider;
        apiKeyGroup.style.display = config.provider === 'openai' ? 'block' : 'none';
    } catch (error) {
        console.error('Failed to load config:', error);
    }
}

async function updateConfig() {
    const provider = providerSelect.value;
    const apiKey = apiKeyInput.value;

    try {
        const response = await fetch(`${API_BASE}/config`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                provider,
                api_key: apiKey || undefined
            })
        });

        const result = await response.json();

        if (response.ok) {
            showNotification(`Switched to ${provider}`, 'success');
            loadStats();
        } else {
            showNotification(result.detail || 'Failed to update config', 'error');
        }
    } catch (error) {
        showNotification('Failed to update config', 'error');
    }
}

async function handleSubmit(e) {
    e.preventDefault();

    const query = chatInput.value.trim();
    if (!query) return;

    // Add user message
    addMessage(query, 'user');
    chatInput.value = '';
    sendBtn.disabled = true;

    // Add loading message
    const loadingId = addLoadingMessage();

    try {
        const response = await fetch(`${API_BASE}/chat`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                query,
                session_id: currentSessionId
            })
        });

        const data = await response.json();

        // Remove loading message
        removeMessage(loadingId);

        if (response.ok) {
            addMessage(data.answer, 'assistant', data.sources);
        } else {
            addMessage(`Error: ${data.detail || 'Something went wrong'}`, 'assistant');
        }
    } catch (error) {
        removeMessage(loadingId);
        addMessage(`Error: ${error.message}. Make sure the server is running.`, 'assistant');
    } finally {
        sendBtn.disabled = false;
        chatInput.focus();
    }
}

function addMessage(content, role, sources = null) {
    const messageDiv = document.createElement('div');
    messageDiv.className = `message ${role}`;
    messageDiv.id = `msg-${Date.now()}`;

    let sourcesHtml = '';
    if (sources && sources.length > 0) {
        sourcesHtml = `
            <div class="sources-container">
                <div class="sources-title">📊 Relevant Motors</div>
                <div class="source-cards">
                    ${sources.map(s => `
                        <div class="source-card">
                            <div class="motor-name">${s.motor_name}</div>
                            <div class="motor-stats">
                                <span class="stat">
                                    <span class="stat-icon">⚡</span>
                                    ${s.kv_rating} KV
                                </span>
                                <span class="stat">
                                    <span class="stat-icon">🚀</span>
                                    ${s.thrust}g @ ${s.throttle}%
                                </span>
                                <span class="stat">
                                    <span class="stat-icon">📈</span>
                                    ${s.efficiency} g/W
                                </span>
                            </div>
                        </div>
                    `).join('')}
                </div>
            </div>
        `;
    }

    // Convert markdown-like formatting
    const formattedContent = formatContent(content);

    messageDiv.innerHTML = `
        <div class="message-content">
            ${formattedContent}
            ${sourcesHtml}
        </div>
    `;

    chatMessages.appendChild(messageDiv);
    scrollToBottom();

    return messageDiv.id;
}

function formatContent(content) {
    // Basic markdown-like formatting
    return content
        .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
        .replace(/\*(.*?)\*/g, '<em>$1</em>')
        .replace(/`(.*?)`/g, '<code>$1</code>')
        .replace(/\n/g, '<br>');
}

function addLoadingMessage() {
    const messageDiv = document.createElement('div');
    messageDiv.className = 'message assistant loading';
    messageDiv.id = `loading-${Date.now()}`;

    messageDiv.innerHTML = `
        <div class="message-content">
            <div class="typing-indicator">
                <span></span>
                <span></span>
                <span></span>
            </div>
            <span>Searching motor database...</span>
        </div>
    `;

    chatMessages.appendChild(messageDiv);
    scrollToBottom();

    return messageDiv.id;
}

function removeMessage(id) {
    const message = document.getElementById(id);
    if (message) {
        message.remove();
    }
}

function scrollToBottom() {
    chatMessages.scrollTop = chatMessages.scrollHeight;
}

function showNotification(message, type = 'info') {
    // Simple notification - you could enhance this
    const colors = {
        success: '#10b981',
        error: '#ef4444',
        info: '#6366f1'
    };

    console.log(`[${type.toUpperCase()}] ${message}`);

    // Could add a toast notification here
}
