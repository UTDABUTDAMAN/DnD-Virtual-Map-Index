const RETRY_INITIAL_DELAY_MS = 1000;
const RETRY_MAX_DELAY_MS = 30000;

export function calculateRetryDelay(attempt, random = Math.random) {
    const baseDelay = Math.min(
        RETRY_INITIAL_DELAY_MS * (2 ** attempt),
        RETRY_MAX_DELAY_MS,
    );
    const jitter = baseDelay * 0.25 * random();
    return Math.min(RETRY_MAX_DELAY_MS, baseDelay + jitter);
}

export class MapPresenceClient {
    constructor({
        url,
        listEl,
        WebSocketImpl = WebSocket,
        setTimeoutImpl = setTimeout,
        clearTimeoutImpl = clearTimeout,
        random = Math.random,
        addPageLifecycleListeners = true,
    }) {
        this.url = url;
        this.listEl = listEl;
        this.WebSocketImpl = WebSocketImpl;
        this.setTimeoutImpl = setTimeoutImpl;
        this.clearTimeoutImpl = clearTimeoutImpl;
        this.random = random;
        this.addPageLifecycleListeners = addPageLifecycleListeners;
        this.ws = null;
        this.retryAttempt = 0;
        this.retryTimer = null;
        this.intentionalClose = false;
        this.handlePageHide = () => this.close();
        this.handleBeforeUnload = () => this.close();
        this.handlePageShow = () => this.connect();
    }

    start() {
        this.connect();
        if (this.addPageLifecycleListeners) {
            window.addEventListener('pagehide', this.handlePageHide);
            window.addEventListener('beforeunload', this.handleBeforeUnload);
            window.addEventListener('pageshow', this.handlePageShow);
        }
    }

    stop() {
        if (this.addPageLifecycleListeners) {
            window.removeEventListener('pagehide', this.handlePageHide);
            window.removeEventListener('beforeunload', this.handleBeforeUnload);
            window.removeEventListener('pageshow', this.handlePageShow);
        }
        this.close();
    }

    connect() {
        this.intentionalClose = false;
        if (
            this.ws
            && (
                this.ws.readyState === this.WebSocketImpl.OPEN
                || this.ws.readyState === this.WebSocketImpl.CONNECTING
            )
        ) {
            return;
        }

        if (this.retryTimer !== null) {
            this.clearTimeoutImpl(this.retryTimer);
            this.retryTimer = null;
        }

        const ws = new this.WebSocketImpl(this.url);
        this.ws = ws;
        ws.onopen = () => {
            if (this.ws === ws) {
                this.retryAttempt = 0;
            }
        };
        ws.onmessage = (event) => {
            if (this.ws === ws) {
                this.handleMessage(event);
            }
        };
        ws.onerror = () => {
            if (this.ws === ws) {
                this.listEl.textContent = 'Offline';
            }
        };
        ws.onclose = (event) => {
            if (this.ws !== ws) return;
            this.ws = null;
            this.listEl.textContent = 'Offline';
            if (
                this.intentionalClose
                || event.code === 1000
                || event.code === 1008
            ) {
                return;
            }
            this.scheduleRetry();
        };
    }

    close() {
        this.intentionalClose = true;
        if (this.retryTimer !== null) {
            this.clearTimeoutImpl(this.retryTimer);
            this.retryTimer = null;
        }
        if (
            this.ws
            && this.ws.readyState !== this.WebSocketImpl.CLOSED
            && this.ws.readyState !== this.WebSocketImpl.CLOSING
        ) {
            this.ws.close(1000);
        }
        this.ws = null;
    }

    scheduleRetry() {
        if (this.retryTimer !== null) return;
        const delay = calculateRetryDelay(this.retryAttempt, this.random);
        this.retryAttempt += 1;
        this.retryTimer = this.setTimeoutImpl(() => {
            this.retryTimer = null;
            this.connect();
        }, delay);
    }

    handleMessage(event) {
        let data;
        try {
            data = JSON.parse(event.data);
        } catch (_) {
            return;
        }
        if (!data || typeof data !== 'object') return;

        if (data.type === 'ping' && typeof data.seq === 'number') {
            this.ws.send(JSON.stringify({ type: 'pong', seq: data.seq }));
            return;
        }
        if (data.type !== 'presence') return;

        if (!data.users || data.users.length === 0) {
            this.listEl.textContent = 'Just you';
            return;
        }

        this.listEl.innerHTML = '';
        data.users.forEach((user) => {
            const pill = document.createElement('span');
            pill.className = `online-pill ${user.role === 'gamemaster' ? 'gm-pill' : 'player-pill'}`;
            pill.textContent = `${user.player_name} (${user.role === 'gamemaster' ? 'GM' : 'Player'})`;
            this.listEl.appendChild(pill);
        });
    }
}

export function createMapPresenceClient(options) {
    const client = new MapPresenceClient(options);
    client.start();
    return client;
}
