// Uses the site like several browsers at once, until a file appears. Fails when one request fails.
//   node visitors.mjs <domain> <stop file>
// It speaks HTTP/2 like every browser: the proxy then asks them to open a new connection, and finishes what is under way.
import { existsSync } from "node:fs";
import { connect, constants } from "node:http2";

const PAGES = ["/api/v1/health/", "/login", "/pravi-logo.png"];
const [domain, stop] = process.argv.slice(2);
// The server promises that it did nothing with this request, so browsers send it again by themselves (RFC 9113, 8.7).
const REFUSED = "refused";
const problems = [];
let requests = 0;

const open = () => {
  const session = connect(`https://${domain}`, { host: "127.0.0.1", servername: domain, rejectUnauthorized: false });
  session.on("error", () => {}); // every request reports its own problem
  return session;
};

const get = (session, path) =>
  new Promise((resolve) => {
    let status;
    const stream = session.request({ ":path": path, ":authority": domain });
    stream.setTimeout(30_000, () => stream.destroy(new Error("no answer in 30 seconds")));
    stream.on("response", (headers) => (status = headers[":status"]));
    stream.on("error", (error) => resolve(stream.rstCode === constants.NGHTTP2_REFUSED_STREAM ? REFUSED : String(error)));
    stream.on("end", () => resolve(status === 200 ? "" : `answered ${status}`));
    stream.on("close", () => resolve("closed without an answer"));
    stream.resume();
  });

async function visit(number) {
  let session;
  while (!existsSync(stop)) {
    // half of them are new visitors every time
    if (!session || session.closed || session.destroyed || number % 2) {
      session?.close();
      session = open();
    }
    const path = PAGES[requests++ % PAGES.length];
    let problem = await get(session, path);
    if (problem === REFUSED) {
      session.close();
      session = open();
      problem = await get(session, path);
    }
    if (problem) problems.push(`${new Date().toISOString().slice(11, 23)} ${path}: ${problem}`);
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  session?.close();
}

await Promise.all(Array.from({ length: 6 }, (_, number) => visit(number)));
console.log(`${requests} requests, ${problems.length} failed`);
console.log(problems.slice(0, 20).join("\n"));
process.exit(problems.length || requests < 50 ? 1 : 0);
