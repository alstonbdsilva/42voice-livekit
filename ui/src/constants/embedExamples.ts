export const HEADLESS_CHAT_EXAMPLE = `let chatState = 'idle';

function withVoice42Widget(callback) {
  if (window.Voice42Widget) {
    callback(window.Voice42Widget);
    return;
  }

  const script = document.getElementById('voice42-widget');
  if (!script) {
    console.error('Voice42 embed script not found');
    return;
  }

  script.addEventListener('load', () => {
    if (window.Voice42Widget) callback(window.Voice42Widget);
  }, { once: true });
}

withVoice42Widget((widget) => {
  widget.onChatStateChange((state) => {
    chatState = state; // idle | starting | ready | waiting | ended | expired | error
  });

  widget.onMessage((text, turn) => {
    appendAgentBubble(text); // render however you want
  });

  document.getElementById('open-chat').addEventListener('click', () => {
    widget.startChat();
  });

  document.getElementById('send-btn').addEventListener('click', async () => {
    const input = document.getElementById('chat-input');
    appendVisitorBubble(input.value);
    const transcript = await widget.sendMessage(input.value);
    if (transcript !== null) input.value = '';
  });

  document.getElementById('end-chat')?.addEventListener('click', async () => {
    await widget.endChat();
  });
});`;
