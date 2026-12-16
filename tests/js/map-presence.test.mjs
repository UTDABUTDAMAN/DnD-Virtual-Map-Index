import assert from 'node:assert/strict';

import {
    calculateRetryDelay,
    MapPresenceClient,
} from '../../project/static/js/map-presence.mjs';

class FakeWebSocket {
    static CONNECTING = 0;
    static OPEN = 1;
    static CLOSING = 2;
    static CLOSED = 3;

    static instances = [];

    constructor(url) {
        this.url = url;
        this.readyState = FakeWebSocket.CONNECTING;
        this.sent = [];
        FakeWebSocket.instances.push(this);
    }

    open() {
        this.readyState = FakeWebSocket.OPEN;
        this.onopen?.();
    }

    message(data) {
        this.onmessage?.({ data });
    }

    send(data) {
        this.sent.push(data);
    }

    close(code) {
        this.closeCode = code;
        this.readyState = FakeWebSocket.CLOSING;
    }

    emitClose(code) {
        this.readyState = FakeWebSocket.CLOSED;
        this.onclose?.({ code });
    }
}

const timers = [];
const setTimeoutImpl = (callback, delay) => {
    const timer = { callback, delay, cleared: false };
    timers.push(timer);
    return timer;
};
const clearTimeoutImpl = (timer) => {
    timer.cleared = true;
};

assert.equal(calculateRetryDelay(0, () => 0), 1000);
assert.equal(calculateRetryDelay(20, () => 0), 30000);

FakeWebSocket.instances = [];
const listEl = { textContent: 'Connecting...', innerHTML: '', appendChild() {} };
const client = new MapPresenceClient({
    url: 'ws://example.test/ws/maps/1',
    listEl,
    WebSocketImpl: FakeWebSocket,
    setTimeoutImpl,
    clearTimeoutImpl,
    random: () => 0,
    addPageLifecycleListeners: false,
});
client.start();

const firstSocket = FakeWebSocket.instances[0];
firstSocket.open();
firstSocket.message(JSON.stringify({ type: 'ping', seq: 7 }));
assert.deepEqual(JSON.parse(firstSocket.sent[0]), { type: 'pong', seq: 7 });

firstSocket.emitClose(1006);
assert.equal(timers.length, 1);
assert.equal(timers[0].delay, 1000);
timers[0].callback();
assert.equal(FakeWebSocket.instances.length, 2);

const secondSocket = FakeWebSocket.instances[1];
secondSocket.open();
secondSocket.emitClose(1006);
assert.equal(timers.length, 2);
assert.equal(timers[1].delay, 1000);

timers[1].callback();
const thirdSocket = FakeWebSocket.instances[2];
thirdSocket.open();
thirdSocket.emitClose(1008);
assert.equal(timers.length, 2);

client.connect();
const fourthSocket = FakeWebSocket.instances[3];
fourthSocket.open();
client.close();
assert.equal(fourthSocket.closeCode, 1000);
assert.equal(timers.length, 2);

console.log('map presence JavaScript tests passed');
