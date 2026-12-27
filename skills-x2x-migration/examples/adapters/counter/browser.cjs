// Launch a clean, local-only preview. No user browser profile is used.
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const {pathToFileURL} = require("node:url");
const req = JSON.parse(fs.readFileSync(0, "utf8"));
const [side,stage] = req.role.split(".");
const file = path.join(req[side],"index.html");
const html = fs.readFileSync(file,"utf8");
async function run() {
  if (stage === "build") {
    for (const [,code] of html.matchAll(/<script>(.*?)<\/script>/gs)) new (require('node:vm').Script)(code);
    if (!html.includes('id="quantity"')) throw Error("missing control");
    return {evidence:"static page and script syntax checked"};
  }
  if (stage === "analyze") {
    return {anchors:{count:{file:"index.html",symbol:"quantity"}}, offset:html.indexOf('id="quantity"')};
  }
  // Only environment failures before opening a page may select a different driver.
  let playwright;
  try {
    playwright = require("playwright");
  } catch (err) {
    if (err.code !== "MODULE_NOT_FOUND") throw err;
    return unavailable("module", err);
  }
  const name = process.env.X2X_ENGINE || "chromium";
  if (!["chromium","firefox","webkit"].includes(name)) throw Error("Unknown engine: " + name);
  let browser;
  try {
    browser = await playwright[name].launch({headless:true,
      executablePath:process.env.X2X_BROWSER || undefined,timeout:10000});
  } catch (err) {
    return unavailable("launch", err);
  }
  try {
    const page = await browser.newPage({viewport:req.policy.viewport, locale:req.policy.locale,
      offline:true, reducedMotion:"reduce",deviceScaleFactor:1});
    await page.goto(pathToFileURL(file).href);
    const button = page.locator("#quantity");
    await button.waitFor({timeout:3000});
    await page.mouse.move(0,0);
    if (stage === "run") return {evidence:{title:await page.title(),visible:await button.isVisible()}};
    const capture = async name => page.screenshot({path:path.join(req.output,name),animations:"disabled"});
    const value = async () => Number(await button.locator("output").evaluate(el=>el.value));
    const interaction = [await value()];
    const components = await button.evaluate(el => {
      const s = getComputedStyle(el);
      const img = el.querySelector("img");
      if (!img.naturalWidth) throw Error("icon did not load");
      return {width:s.width,height:s.height,font:s.fontSize,color:s.color,background:s.backgroundColor,
        radius:s.borderRadius,gap:s.gap,icon:img.getAttribute("src"),iconSize:[img.width,img.height]};
    });
    const tree = await button.evaluate(el => el.outerHTML.replace(/ onclick="[^"]*"/g,""));
    const bytes = fs.readFileSync(path.join(req[side],components.icon));
    const resources = {icon:crypto.createHash("sha256").update(bytes).digest("hex")};
    fs.writeFileSync(path.join(req.output,"before.html"),await page.content());
    await capture("before.png");
    const actions = [];
    for(const action of req.case.actions) {
      if(action !== "increment") throw Error("unsupported action");
      await button.click();
      actions.push("increment");
      interaction.push(await value());
    }
    await capture("after.png");
    fs.writeFileSync(path.join(req.output,"after.html"),await page.content());
    return {id:req.case.id,consumedInput:{start:interaction[0]},actions,stable:true,viewport:page.viewportSize(),
      observations:{tree,components,interaction,resources,logic:await value(),screenshot:"before.png",after:"after.png"}};
  } finally {await browser.close()}
}
function unavailable(phase, err) {
  console.error(err);
  process.exitCode = 75;
  return {ok:false,code:"BROWSER_UNAVAILABLE",phase,reason:err.message.split("\n")[0]};
}
run().then(result=>console.log(JSON.stringify({ok:true,...result}))).catch(e=>{console.error(e);process.exitCode=2});
