// Outbound webhook URL guard: blocks non-http(s), embedded credentials, non-standard ports,
// loopback/private/link-local/reserved IPs, and DNS records that resolve to them.
import dns from "node:dns/promises";
import net from "node:net";

function http400(message) {
  return Object.assign(new Error(message), { status: 400 });
}

function parseIpv4(ip) {
  const parts = ip.split(".");
  if (parts.length !== 4) return null;
  const nums = [];
  for (const part of parts) {
    if (!/^\d{1,3}$/.test(part)) return null;
    const n = Number(part);
    if (n < 0 || n > 255) return null;
    nums.push(n);
  }
  return nums;
}

function isBlockedIpv4(octets) {
  const [a, b, c] = octets;
  if (a === 0) return true; // 0.0.0.0/8
  if (a === 10) return true; // 10.0.0.0/8
  if (a === 100 && b >= 64 && b <= 127) return true; // 100.64.0.0/10
  if (a === 127) return true; // 127.0.0.0/8
  if (a === 169 && b === 254) return true; // 169.254.0.0/16
  if (a === 172 && b >= 16 && b <= 31) return true; // 172.16.0.0/12
  if (a === 192 && b === 0 && c === 0) return true; // 192.0.0.0/24
  if (a === 192 && b === 0 && c === 2) return true; // 192.0.2.0/24
  if (a === 192 && b === 168) return true; // 192.168.0.0/16
  if (a === 198 && (b === 18 || b === 19)) return true; // 198.18.0.0/15
  if (a === 198 && b === 51 && c === 100) return true; // 198.51.100.0/24
  if (a === 203 && b === 0 && c === 113) return true; // 203.0.113.0/24
  if (a >= 224) return true; // 224.0.0.0/4 multicast & 240.0.0.0/4 reserved
  return false;
}

function expandIpv6(ip) {
  let raw = ip.toLowerCase();
  // Convert trailing dotted-quad IPv4 (e.g. ::ffff:127.0.0.1) to two hex groups.
  const lastColon = raw.lastIndexOf(":");
  if (lastColon !== -1 && raw.slice(lastColon + 1).includes(".")) {
    const v4 = parseIpv4(raw.slice(lastColon + 1));
    if (!v4) return null;
    const hi = ((v4[0] << 8) | v4[1]).toString(16);
    const lo = ((v4[2] << 8) | v4[3]).toString(16);
    raw = `${raw.slice(0, lastColon + 1)}${hi}:${lo}`;
  }
  const halves = raw.split("::");
  if (halves.length > 2) return null;
  const left = halves[0] ? halves[0].split(":").filter(Boolean) : [];
  const right = halves.length === 2 && halves[1] ? halves[1].split(":").filter(Boolean) : [];
  const missing = 8 - left.length - right.length;
  if (halves.length === 2 ? missing < 0 : missing !== 0) return null;
  const groups = halves.length === 2 ? [...left, ...Array(missing).fill("0"), ...right] : left;
  if (groups.length !== 8) return null;
  const out = [];
  for (const g of groups) {
    if (!/^[0-9a-f]{1,4}$/.test(g)) return null;
    out.push(parseInt(g, 16));
  }
  return out;
}

export function isBlockedIp(ip) {
  if (typeof ip !== "string") return true;
  let cleaned = ip.trim().replace(/^\[|\]$/g, "");
  const zoneIdx = cleaned.indexOf("%");
  if (zoneIdx !== -1) cleaned = cleaned.slice(0, zoneIdx);
  const family = net.isIP(cleaned);
  if (family === 4) {
    const v4 = parseIpv4(cleaned);
    return !v4 || isBlockedIpv4(v4);
  }
  if (family === 6) {
    const groups = expandIpv6(cleaned);
    if (!groups) return true;
    const [g0, g1, g2, g3, g4, g5, g6, g7] = groups;
    // Unspecified :: or loopback ::1
    if (g0 === 0 && g1 === 0 && g2 === 0 && g3 === 0 && g4 === 0 && g5 === 0 && g6 === 0 && (g7 === 0 || g7 === 1)) {
      return true;
    }
    // IPv4-mapped IPv6 ::ffff:0:0/96
    if (g0 === 0 && g1 === 0 && g2 === 0 && g3 === 0 && g4 === 0 && g5 === 0xffff) {
      return isBlockedIpv4([g6 >> 8, g6 & 0xff, g7 >> 8, g7 & 0xff]);
    }
    // NAT64 well-known prefix 64:ff9b::/96
    if (g0 === 0x0064 && g1 === 0xff9b && g2 === 0 && g3 === 0 && g4 === 0 && g5 === 0) {
      return true;
    }
    // Discard-only prefix 100::/64
    if (g0 === 0x0100 && g1 === 0 && g2 === 0 && g3 === 0) {
      return true;
    }
    // Unique local fc00::/7
    if ((g0 & 0xfe00) === 0xfc00) return true;
    // Link-local fe80::/10
    if ((g0 & 0xffc0) === 0xfe80) return true;
    // Multicast ff00::/8
    if ((g0 & 0xff00) === 0xff00) return true;
    return false;
  }
  return true; // Fail-closed on unparseable IP
}

export function assertWebhookUrlSyntax(rawUrl) {
  let u;
  try {
    u = new URL(String(rawUrl || "").trim());
  } catch {
    throw http400("Webhook must be a valid http(s) URL");
  }
  if (u.protocol !== "http:" && u.protocol !== "https:") {
    throw http400("Webhook must be an http(s) URL");
  }
  if (u.username || u.password) {
    throw http400("Webhook URL must not include embedded credentials");
  }
  if (u.port) {
    const allowedPort = u.protocol === "https:" ? "443" : "80";
    if (u.port !== allowedPort) {
      throw http400(`Webhook port must be standard (${allowedPort} for ${u.protocol})`);
    }
  }
  const host = u.hostname.replace(/^\[|\]$/g, "").toLowerCase();
  if (
    !host ||
    host === "localhost" ||
    host.endsWith(".localhost") ||
    host.endsWith(".local") ||
    host.endsWith(".internal") ||
    host === "metadata.google.internal"
  ) {
    throw http400("Webhook host is not allowed (local/internal addresses blocked)");
  }
  if (net.isIP(host) && isBlockedIp(host)) {
    throw http400("Webhook IP address is not allowed (private/loopback/reserved blocked)");
  }
  return u.href;
}

export async function assertSafeWebhookUrl(rawUrl) {
  const href = assertWebhookUrlSyntax(rawUrl);
  const u = new URL(href);
  const host = u.hostname.replace(/^\[|\]$/g, "");
  if (net.isIP(host)) {
    if (isBlockedIp(host)) {
      throw http400("Webhook IP address is not allowed (private/loopback/reserved blocked)");
    }
    return href;
  }
  let records;
  try {
    records = await dns.lookup(host, { all: true, verbatim: true });
  } catch {
    throw http400("Webhook hostname could not be resolved");
  }
  if (!Array.isArray(records) || records.length === 0) {
    throw http400("Webhook hostname resolved to no addresses");
  }
  for (const rec of records) {
    if (!rec?.address || isBlockedIp(rec.address)) {
      throw http400("Webhook hostname resolves to a blocked local/private address");
    }
  }
  return href;
}
