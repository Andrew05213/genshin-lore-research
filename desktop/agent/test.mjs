import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, mkdir, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { spawn, execFileSync } from "node:child_process";
import http from "node:http";
const bundle = path.resolve("dist/agent.mjs");
function run(cwd, req, mockServer) {
  return new Promise((resolve, reject) => {
    const args = [];
    if (mockServer) {
      // Preserve the preset URL through Pi's request construction, then send only to loopback.
      const preload = `
        const send = globalThis.fetch;
        globalThis.fetch = (url, options) => send(
          "http://127.0.0.1:${mockServer.address().port}" + new URL(url).pathname, options
        );
      `;
      args.push("--import", "data:text/javascript," + encodeURIComponent(preload));
    }
    const p = spawn(process.execPath, [...args, bundle], { cwd });
    let out = "",
      err = "";
    p.stdout.on("data", (x) => (out += x));
    p.stderr.on("data", (x) => (err += x));
    p.on("error", reject);
    p.on("close", (code) => {
      try {
        resolve({ code, rows: out.trim().split("\n").map(JSON.parse), err });
      } catch (e) {
        reject(Error(out + " " + err));
      }
    });
    p.stdin.end(JSON.stringify(req) + "\n");
  });
}
test("rejects non-local HTTP and does not expose key", async () => {
  const r = await run(process.cwd(), {
    action: "test",
    baseUrl: "http://example.com",
    model: "x",
    apiKey: "secret-test",
  });
  assert.equal(r.code, 1);
  assert.equal(r.rows[0].type, "error");
  assert.ok(!JSON.stringify(r).includes("secret-test"));
});
test("rejects unknown protocols before sending a request", async () => {
  const result = await run(process.cwd(), {
    action: "test", baseUrl: "http://localhost:1/v1", model: "mock", apiProtocol: "invalid",
  });
  assert.equal(result.code, 1);
  assert.match(result.rows.at(-1).text, /不支持的接口协议/);
});
test("local and DeepSeek defaults and explicit Chat Completions", async () => {
  const paths = [];
  const server = http.createServer(async (req, res) => {
    paths.push(req.url);
    for await (const _ of req) {
    }
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    res.end(
      "data: " +
        JSON.stringify({
          id: "test",
          object: "chat.completion.chunk",
          created: 1,
          model: "mock",
          choices: [
            {
              index: 0,
              delta: { role: "assistant", content: "OK" },
              finish_reason: null,
            },
          ],
        }) +
        "\n\ndata: " +
        JSON.stringify({
          id: "test",
          object: "chat.completion.chunk",
          created: 1,
          model: "mock",
          choices: [{ index: 0, delta: {}, finish_reason: "stop" }],
        }) +
        "\n\ndata: [DONE]\n\n",
    );
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  try {
    const r = await run(process.cwd(), {
      action: "test",
      baseUrl: `http://127.0.0.1:${server.address().port}/v1`,
      model: "mock",
    });
    assert.equal(r.code, 0, JSON.stringify(r));
    assert.equal(r.rows.at(-1).type, "answer");
    const deepseek = await run(process.cwd(), {
      action: "test", baseUrl: "https://api.deepseek.com",
      model: "deepseek-flash", apiKey: "fixture",
    }, server);
    assert.equal(deepseek.code, 0, JSON.stringify(deepseek));
    for (const baseUrl of ["https://gateway.example/api/v1/", "https://api.openai.com/v1"]) {
      const chat = await run(process.cwd(), {
        action: "test", baseUrl, model: "mock", apiKey: "fixture", apiProtocol: "chat-completions",
      }, server);
      assert.equal(chat.code, 0, JSON.stringify(chat));
    }
    assert.deepEqual(paths, [
      "/v1/chat/completions", "/chat/completions", "/api/v1/chat/completions", "/v1/chat/completions",
    ]);
  } finally {
    server.close();
  }
});
test("local search and model tool calls use the synthetic MCP service", async (t) => {
  const dir = await mkdtemp(path.join(tmpdir(), "genshin-agent-"));
  try {
    await mkdir(path.join(dir, "scripts"));
    await writeFile(
      path.join(dir, "profile.json"),
      JSON.stringify({ corpus_ref: "synthetic" }),
    );
    await writeFile(
      path.join(dir, "config.json"),
      JSON.stringify({ profile: "profile.json" }),
    );
    await writeFile(
      path.join(dir, "scripts", "serve_dialogue.py"),
      `import sys,json\nnames=['describe_corpus','search_evidence','read_evidence','follow_evidence','inspect_evidence']\nfor line in sys.stdin:\n r=json.loads(line); m=r.get('method'); i=r.get('id')\n if i is None: continue\n if m=='initialize': result={'protocolVersion':'2025-06-18','capabilities':{'tools':{}},'serverInfo':{'name':'mock','version':'1'}}\n elif m=='tools/list': result={'tools':[{'name':n,'inputSchema':{'type':'object','properties':{}}} for n in names]}\n elif m=='tools/call':\n  n=r['params']['name']; a=r['params']['arguments']; data={}\n  if n=='search_evidence': data={'items':[{'evidence_ref':'name:person'},{'evidence_ref':'exact:body'}],'reading_view':{'body_previews':[{'citation_handle':'preview:one','raw_text':'不应直接展示的预览','source_title':'合成标题'},{'citation_handle':'preview:two','raw_text':'重复候选'}],'body_item_indexes':[1],'next_actions':[{'tool':'read_evidence','arguments':{'corpus_ref':'synthetic','evidence_ref':'name:person','view':'dialogue','limit':20}}]}}\n  if n=='read_evidence':\n   ref=a['evidence_ref']\n   if a.get('view')=='dialogue' and a.get('detail')=='full': data={'view':'dialogue','nodes':[{'texts':[{'raw_text':'补充上下文','citation_handle':'dialog:three'}]}]}\n   elif a.get('view')=='dialogue': data={'view':'dialogue','nodes':[{'texts':[{'raw_text':'来源标注的对白','citation_handle':'dialog:one'},{'raw_text':'来源上下文','citation_handle':'dialog:two'}],'context_action':{'tool':'read_evidence','arguments':{'evidence_ref':'dialog:one','view':'dialogue','detail':'full','locale':'CHS','limit':3}}}]}\n   elif ref=='preview:one': data={'raw_text':'完整合成正文','citation_handle':'read:one','evidence_ref':'exact:one'}\n   elif ref=='preview:two': data={'raw_text':'重复正文','citation_handle':'read:two','evidence_ref':'exact:one'}\n   else: data={'raw_text':'不应配错的正文','citation_handle':'read:bad','evidence_ref':'exact:body'}\n  if n=='inspect_evidence': data={'evidence_ref':{'read:one':'exact:one','read:two':'exact:one','read:bad':'exact:wrong','dialog:one':'exact:dialog1','dialog:two':'exact:dialog2','dialog:three':'exact:dialog3'}[a['evidence_ref']]}\n  result={'content':[{'type':'text','text':json.dumps({'status':'ok','corpus_ref':'synthetic','data':data},ensure_ascii=False)}]}\n else: result={}\n print(json.dumps({'jsonrpc':'2.0','id':i,'result':result},ensure_ascii=False),flush=True)\n`,
    );
    const python =
      process.platform === "win32"
        ? execFileSync("where.exe", ["python"], { encoding: "utf8" })
            .trim()
            .split(/\r?\n/)[0]
        : "python3";
    const r = await run(dir, {
      action: "search",
      query: "合成",
      python,
      config: path.join(dir, "config.json"),
    });
    assert.equal(r.code, 0, JSON.stringify(r));
    assert.deepEqual(
      r.rows.filter((x) => x.type === "source").map((x) => [x.text, x.ref]),
      [
        ["完整合成正文", "exact:one"],
        ["来源标注的对白", "exact:dialog1"],
        ["来源上下文", "exact:dialog2"],
        ["补充上下文", "exact:dialog3"],
      ],
    );
    assert.match(r.rows.at(-1).text, /展示 4 条/);
    assert.ok(!JSON.stringify(r.rows).includes("name:person"));
    let requests = 0;
    const ai = http.createServer(async (req, res) => {
      assert.equal(req.url, "/v1/chat/completions");
      for await (const _ of req) {
      }
      requests++;
      res.writeHead(200, { "Content-Type": "text/event-stream" });
      const delta =
        requests === 1
          ? {
              role: "assistant",
              tool_calls: [
                {
                  index: 0,
                  id: "call_1",
                  type: "function",
                  function: {
                    name: "search_evidence",
                    arguments: '{\"query\":\"合成\"}',
                  },
                },
              ],
            }
          : { role: "assistant", content: "已找到候选。" };
      const finish = requests === 1 ? "tool_calls" : "stop";
      res.end(
        "data: " +
          JSON.stringify({
            id: "mock",
            object: "chat.completion.chunk",
            created: 1,
            model: "mock",
            choices: [{ index: 0, delta, finish_reason: null }],
          }) +
          "\n\ndata: " +
          JSON.stringify({
            id: "mock",
            object: "chat.completion.chunk",
            created: 1,
            model: "mock",
            choices: [{ index: 0, delta: {}, finish_reason: finish }],
          }) +
          "\n\ndata: [DONE]\n\n",
      );
    });
    await new Promise((done) => ai.listen(0, "127.0.0.1", done));
    try {
      const ask = await run(dir, {
        action: "ask",
        query: "调查合成",
        python,
        config: path.join(dir, "config.json"),
        baseUrl: `http://127.0.0.1:${ai.address().port}/v1`,
        apiProtocol: "chat-completions",
        model: "mock",
      });
      assert.equal(ask.code, 0, JSON.stringify(ask));
      assert.equal(requests, 2);
      assert.ok(
        ask.rows.some(
          (x) => x.type === "progress" && x.text.includes("search_evidence"),
        ),
      );
      assert.equal(ask.rows.at(-1).type, "answer");
    } finally {
      ai.close();
    }
    for (const [name, baseUrl, apiProtocol, expected] of [
      ["OpenAI default", "https://api.openai.com/v1", undefined, "/v1/responses"],
      ["custom Responses", "https://gateway.example/api/v1/", "responses", "/api/v1/responses"],
    ]) {
      await t.test(name + " supports test, history and tool follow-up", async () => {
        const requests = [];
        const server = http.createServer(async (req, res) => {
          let body = "";
          req.setEncoding("utf8");
          for await (const chunk of req) body += chunk;
          requests.push({ path: req.url, body: JSON.parse(body) });
          const item = requests.length === 2
            ? { type: "function_call", id: "fc_1", call_id: "call_1",
                name: "search_evidence", arguments: '{"query":"合成"}' }
            : { type: "message", id: "msg_1", role: "assistant",
                content: [{ type: "output_text", text: "OK", annotations: [] }] };
          res.writeHead(200, { "Content-Type": "text/event-stream" });
          for (const event of [
            { type: "response.output_item.added", item },
            { type: "response.output_item.done", item },
            { type: "response.completed", response: { status: "completed" } },
          ]) res.write("data: " + JSON.stringify(event) + "\n\n");
          res.end();
        });
        await new Promise((done) => server.listen(0, "127.0.0.1", done));
        try {
          const preset = { baseUrl, apiProtocol, model: "gpt-4.1-mini", apiKey: "fixture" };
          const check = await run(dir, { ...preset, action: "test" }, server);
          assert.equal(check.code, 0, JSON.stringify(check));
          const ask = await run(dir, {
            ...preset, action: "ask", python, config: path.join(dir, "config.json"),
            history: [{ role: "assistant", content: "上一轮" }], query: "调查合成",
          }, server);
          assert.equal(ask.code, 0, JSON.stringify(ask));
          assert.equal(ask.rows.at(-1).text, "OK");
          assert.equal(requests.length, 3);
          for (const { path, body } of requests) {
            assert.equal(path, expected);
            assert.equal(body.store, false);
            assert.equal(body.stream, true);
            assert.ok(Array.isArray(body.input));
          }
          assert.ok(requests[1].body.tools.some((x) => x.name === "search_evidence"));
          assert.ok(requests[1].body.input.some((x) => x.role === "assistant" && x.content[0].text === "上一轮"));
          const result = requests[2].body.input.find((x) => x.type === "function_call_output");
          assert.equal(result.call_id, "call_1");
          assert.match(result.output, /exact:body/);
        } finally {
          server.close();
        }
      });
    }
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});
