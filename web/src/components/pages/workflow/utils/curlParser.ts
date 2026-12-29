/**
 * cURL 命令解析器（curlParser.ts）
 *
 * 设计思想：
 * 1. 先做词法分析（tokenizeShellCommand）：把多行 `\` 续行、单引号 `'...'`、双引号 `"..."`、
 *    反斜杠转义还原为标准参数列表 tokens，时间复杂度 O(N)（N 为输入字符串长度）；
 * 2. 再按 POSIX / curl 常用参数逐个解析：
 *    - 方法：-X / --request / -I / --head（若未显式指定且携带 body，则自动推断为 POST）
 *    - URL 与 Query：自动拆分 URL 中的 `?a=1&b=2` 到 `query_params`，同时保留干净的基础 URL
 *    - 请求头：-H / --header、-A / --user-agent、-e / --referer、-b / --cookie、-u / --user（自动转 Basic Auth）
 *    - 请求体：
 *      - `-F / --form` -> body_type = "form-data"（支持 `k=v` 文本与 `k=@file` 文件占位）
 *      - `--data-urlencode` 或 `Content-Type: application/x-www-form-urlencoded` -> "x-www-form-urlencoded"
 *      - `--json` 或 `Content-Type: application/json` 或合法 JSON 对象/数组 -> "json"
 *      - `--data-binary` -> "binary"（若为文本则退回 raw）
 *      - `-d / --data / --data-raw / --data-ascii` -> 自动识别 JSON / form-urlencoded / raw
 *    - SSL 校验：-k / --insecure -> verify_ssl = false
 */
import type {
  HttpBodyType,
  HttpFormDataItem,
  HttpKeyValueItem,
  HttpMethod,
} from "@/types/workflow";

export interface ParsedCurlResult {
  method: HttpMethod;
  url: string;
  headers: HttpKeyValueItem[];
  query_params: HttpKeyValueItem[];
  body_type: HttpBodyType;
  body: unknown;
  verify_ssl: boolean;
}

const VALID_METHODS = new Set<HttpMethod>(["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"]);

/**
 * 将类似 Shell 的命令行字符串拆分为参数 token 数组。
 * 支持：
 * - 行尾反斜杠续行（`\\\n` / `\\\r\n`）
 * - 单引号内原样保留（含空格、双引号、JSON 文本）
 * - 双引号内支持 `\"`、`\\`、`\n`、`\t` 等常见转义
 * - `$'...'` ANSI-C 风格引号（Chrome DevTools "Copy as cURL" 常见输出）
 *
 * 参数:
 *   input: 用户粘贴的原始 cURL 文本
 * 返回:
 *   拆分后的参数字符串数组
 */
export function tokenizeShellCommand(input: string): string[] {
  // 预处理：去除多行续行符（反斜杠 + 换行）
  const normalized = input.replace(/\\\r?\n/g, " ").trim();
  const tokens: string[] = [];
  let current = "";
  let inToken = false;
  let i = 0;

  while (i < normalized.length) {
    const ch = normalized[i];

    // 空白字符结束当前 token
    if (/\s/.test(ch)) {
      if (inToken) {
        tokens.push(current);
        current = "";
        inToken = false;
      }
      i += 1;
      continue;
    }

    inToken = true;

    // 兼容 Chrome 复制的 $'...' ANSI-C 引号写法
    if (ch === "$" && normalized[i + 1] === "'") {
      i += 2;
      while (i < normalized.length && normalized[i] !== "'") {
        if (normalized[i] === "\\" && i + 1 < normalized.length) {
          const next = normalized[i + 1];
          if (next === "n") current += "\n";
          else if (next === "r") current += "\r";
          else if (next === "t") current += "\t";
          else current += next;
          i += 2;
        } else {
          current += normalized[i];
          i += 1;
        }
      }
      i += 1; // 跳过结束单引号
      continue;
    }

    // 单引号：内部所有字符原样保留，不解析转义
    if (ch === "'") {
      i += 1;
      while (i < normalized.length && normalized[i] !== "'") {
        current += normalized[i];
        i += 1;
      }
      i += 1;
      continue;
    }

    // 双引号：内部支持反斜杠转义
    if (ch === '"') {
      i += 1;
      while (i < normalized.length && normalized[i] !== '"') {
        if (normalized[i] === "\\" && i + 1 < normalized.length) {
          const next = normalized[i + 1];
          if (next === '"' || next === "\\" || next === "$" || next === "`") {
            current += next;
            i += 2;
            continue;
          }
        }
        current += normalized[i];
        i += 1;
      }
      i += 1;
      continue;
    }

    // 非引号内的反斜杠转义
    if (ch === "\\" && i + 1 < normalized.length) {
      current += normalized[i + 1];
      i += 2;
      continue;
    }

    current += ch;
    i += 1;
  }

  if (inToken) {
    tokens.push(current);
  }

  return tokens;
}

/**
 * 尝试拆分 URL 中的查询字符串到 query_params 列表，返回干净的基础 URL。
 *
 * 参数:
 *   rawUrl: 原始 URL（可能包含 ?a=1&b=2）
 * 返回:
 *   { baseUrl, params }
 */
function splitUrlAndQuery(rawUrl: string): {
  baseUrl: string;
  params: HttpKeyValueItem[];
} {
  const qIndex = rawUrl.indexOf("?");
  if (qIndex === -1) {
    return { baseUrl: rawUrl, params: [] };
  }
  const baseUrl = rawUrl.slice(0, qIndex);
  const hashIndex = rawUrl.indexOf("#", qIndex);
  const queryStr = hashIndex === -1 ? rawUrl.slice(qIndex + 1) : rawUrl.slice(qIndex + 1, hashIndex);
  const params: HttpKeyValueItem[] = [];

  if (queryStr) {
    const searchParams = new URLSearchParams(queryStr);
    searchParams.forEach((value, key) => {
      params.push({ key, value });
    });
  }
  return { baseUrl, params };
}

/**
 * 解析形如 "a=1&b=2" 的 x-www-form-urlencoded 字符串为键值对数组。
 *
 * 参数:
 *   raw: 表单编码字符串
 * 返回:
 *   键值对列表
 */
function parseUrlEncodedPairs(raw: string): HttpKeyValueItem[] {
  const pairs: HttpKeyValueItem[] = [];
  const searchParams = new URLSearchParams(raw);
  searchParams.forEach((value, key) => {
    pairs.push({ key, value });
  });
  return pairs;
}

/**
 * 解析完整的 cURL 命令，转换为 HTTP 请求节点配置（支持导入后一键覆盖表单）。
 *
 * 参数:
 *   curlText: 用户粘贴的 cURL 命令字符串
 * 返回:
 *   解析后的 HttpNodeConfig 子集（method / url / headers / query_params / body_type / body / verify_ssl）
 * 异常:
 *   Error: 当输入为空、不是有效的 cURL 命令或未能解析出 URL 时抛出中文提示
 */
export function parseCurlCommand(curlText: string): ParsedCurlResult {
  const trimmed = curlText.trim();
  if (!trimmed) {
    throw new Error("请输入 cURL 命令");
  }

  const tokens = tokenizeShellCommand(trimmed);
  if (tokens.length === 0) {
    throw new Error("无法解析 cURL 命令，请检查格式");
  }

  // 允许用户粘贴时带或不带开头的 "curl"
  let idx = 0;
  if (tokens[0].toLowerCase() === "curl") {
    idx = 1;
  }

  let explicitMethod: HttpMethod | null = null;
  let forceGet = false;
  let rawUrl = "";
  let verifySsl = true;
  const headers: HttpKeyValueItem[] = [];
  const formItems: HttpFormDataItem[] = [];
  const dataParts: string[] = [];
  const urlEncodedParts: string[] = [];
  let hasJsonFlag = false;
  let hasBinaryFlag = false;

  // 辅助函数：安全读取下一个参数值
  const takeNext = (): string => {
    idx += 1;
    return idx < tokens.length ? tokens[idx] : "";
  };

  for (; idx < tokens.length; idx += 1) {
    const token = tokens[idx];

    if (token === "-X" || token === "--request") {
      const m = takeNext().toUpperCase() as HttpMethod;
      if (VALID_METHODS.has(m)) {
        explicitMethod = m;
      }
    } else if (token.startsWith("-X") && token.length > 2) {
      const m = token.slice(2).toUpperCase() as HttpMethod;
      if (VALID_METHODS.has(m)) {
        explicitMethod = m;
      }
    } else if (token === "-I" || token === "--head") {
      explicitMethod = "HEAD";
    } else if (token === "-G" || token === "--get") {
      forceGet = true;
    } else if (token === "-k" || token === "--insecure") {
      verifySsl = false;
    } else if (token === "--url") {
      rawUrl = takeNext();
    } else if (token === "-H" || token === "--header") {
      const headerLine = takeNext();
      const colonIdx = headerLine.indexOf(":");
      if (colonIdx > 0) {
        headers.push({
          key: headerLine.slice(0, colonIdx).trim(),
          value: headerLine.slice(colonIdx + 1).trim(),
        });
      }
    } else if (token === "-A" || token === "--user-agent") {
      headers.push({ key: "User-Agent", value: takeNext() });
    } else if (token === "-e" || token === "--referer") {
      headers.push({ key: "Referer", value: takeNext() });
    } else if (token === "-b" || token === "--cookie") {
      headers.push({ key: "Cookie", value: takeNext() });
    } else if (token === "-u" || token === "--user") {
      // Basic Auth：使用 btoa 编码 username:password
      const cred = takeNext();
      if (cred) {
        try {
          headers.push({ key: "Authorization", value: `Basic ${btoa(cred)}` });
        } catch {
          headers.push({ key: "Authorization", value: `Basic ${cred}` });
        }
      }
    } else if (token === "-F" || token === "--form" || token === "--form-string") {
      const field = takeNext();
      const eqIdx = field.indexOf("=");
      if (eqIdx > 0) {
        const key = field.slice(0, eqIdx).trim();
        const val = field.slice(eqIdx + 1);
        // curl 中 `-F file=@/path/to/a.png` 表示文件字段；导入后留空等待用户选择文件类型变量
        if (token !== "--form-string" && val.startsWith("@")) {
          formItems.push({ key, type: "file", value: "" });
        } else {
          formItems.push({ key, type: "text", value: val });
        }
      }
    } else if (token === "--data-urlencode") {
      urlEncodedParts.push(takeNext());
    } else if (token === "--json") {
      hasJsonFlag = true;
      dataParts.push(takeNext());
    } else if (token === "--data-binary") {
      hasBinaryFlag = true;
      dataParts.push(takeNext());
    } else if (
      token === "-d" ||
      token === "--data" ||
      token === "--data-raw" ||
      token === "--data-ascii"
    ) {
      dataParts.push(takeNext());
    } else if (token.startsWith("-")) {
      // 其他常见带参 flag（如 --max-time / -m / -o / --connect-timeout）跳过其参数，避免误识别成 URL
      const flagsWithArg = new Set([
        "-m",
        "--max-time",
        "--connect-timeout",
        "-o",
        "--output",
        "--proxy",
        "-x",
        "--cacert",
        "--cert",
        "--key",
      ]);
      if (flagsWithArg.has(token)) {
        takeNext();
      }
    } else if (!rawUrl) {
      // 第一个非 flag 的位置参数即目标 URL
      rawUrl = token;
    }
  }

  if (!rawUrl) {
    throw new Error("未在 cURL 命令中找到有效的请求 URL");
  }

  // 补齐默认协议，防止裸域名解析异常
  const normalizedUrl =
    /^https?:\/\//i.test(rawUrl) || rawUrl.startsWith("{{") ? rawUrl : `https://${rawUrl}`;
  const { baseUrl, params } = splitUrlAndQuery(normalizedUrl);

  // 读取 Content-Type 请求头（大小写不敏感）辅助判断 body_type
  const contentTypeHeader =
    headers.find((h) => h.key.toLowerCase() === "content-type")?.value.toLowerCase() ?? "";

  let bodyType: HttpBodyType = "none";
  let body: unknown = null;

  // 若带 -G / --get，curl 会把 -d / --data-urlencode 数据追加到 query_params 而不是 body
  if (forceGet) {
    for (const part of [...dataParts, ...urlEncodedParts]) {
      params.push(...parseUrlEncodedPairs(part));
    }
  } else if (formItems.length > 0) {
    bodyType = "form-data";
    body = formItems;
  } else if (urlEncodedParts.length > 0) {
    bodyType = "x-www-form-urlencoded";
    body = parseUrlEncodedPairs(urlEncodedParts.join("&"));
  } else if (dataParts.length > 0) {
    const joined = dataParts.join("&");
    if (contentTypeHeader.includes("application/x-www-form-urlencoded")) {
      bodyType = "x-www-form-urlencoded";
      body = parseUrlEncodedPairs(joined);
    } else if (hasJsonFlag || contentTypeHeader.includes("application/json")) {
      bodyType = "json";
      // 尝试美化 JSON 字符串，解析失败则保留原样（可能含 {{var}} 占位符）
      try {
        body = JSON.stringify(JSON.parse(joined), null, 2);
      } catch {
        body = joined;
      }
    } else if (hasBinaryFlag && joined.startsWith("@")) {
      // `--data-binary @file` 导入后切换为 binary 模式，由用户选择文件类型变量
      bodyType = "binary";
      body = "";
    } else {
      // 无 Content-Type 时，尝试判断是否为 JSON 对象/数组
      const trimmedData = joined.trim();
      if (
        (trimmedData.startsWith("{") && trimmedData.endsWith("}")) ||
        (trimmedData.startsWith("[") && trimmedData.endsWith("]"))
      ) {
        try {
          body = JSON.stringify(JSON.parse(trimmedData), null, 2);
          bodyType = "json";
        } catch {
          bodyType = "raw";
          body = joined;
        }
      } else {
        bodyType = "raw";
        body = joined;
      }
    }
  }

  // 推断最终 HTTP 方法：若未显式传 -X，有请求体时默认 POST，否则 GET
  const method: HttpMethod = forceGet
    ? "GET"
    : explicitMethod ?? (bodyType !== "none" ? "POST" : "GET");

  return {
    method,
    url: baseUrl,
    headers,
    query_params: params,
    body_type: bodyType,
    body,
    verify_ssl: verifySsl,
  };
}
