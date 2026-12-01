const notify = (kind, data) => window.webkit.messageHandlers.stage.postMessage(JSON.stringify({kind, data, page: location.href}));
async function start() {
    const player = window.RufflePlayer.newest().createPlayer();
    document.body.append(player);
    const api = player.ruffle();
    window.stage = api;
    player.tabIndex = 0;
    player.addEventListener("loadedmetadata", () => {
        requestAnimationFrame(() => {
            notify("ready", api.metadata);
            player.focus();
        });
    }, {once: true});
    await api.load({url: "/movie.swf"});
}
start().catch(error => notify("error", String(error)));
