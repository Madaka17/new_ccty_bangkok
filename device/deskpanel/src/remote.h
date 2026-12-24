#pragma once
// Web remote: the HTML page and the JSON/POST routes on the panel's WebServer (port 80).
// remote.cpp owns no app state; main.cpp supplies everything through RemoteHooks.
#include <Arduino.h>
#include <WebServer.h>
#include <functional>

struct RemoteHooks {
  std::function<void(String& out)> getStateJson;   // fills the whole /api/state body
  std::function<void(int page)> setPage;           // page already validated 0..2; main redraws at once
  std::function<void()> nextPage;
  std::function<void()> prevPage;
  std::function<void(int v)> setBrightness;        // v already clamped 5..100
  std::function<void()> reboot;                    // main restarts shortly after this
};

// Registers GET /, GET /api/state, POST /api/page, POST /api/brightness, POST /api/reboot.
void remoteBegin(WebServer& server, const RemoteHooks& hooks);
