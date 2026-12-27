// Counter-specific UI bindings for the generic Computer Use capture helper.
const counterAdapter = {
  read: tab => tab.playwright.getByRole("button",{name:"Quantity"}).evaluate(el => {
    const style = getComputedStyle(el), img = el.querySelector("img"), rect = el.getBoundingClientRect();
    if (!img.naturalWidth || !rect.width || !rect.height) throw Error("Missing control or icon");
    return {
      viewport:{width:innerWidth,height:innerHeight},
      value:Number(el.querySelector("output").textContent),
      dom:el.outerHTML,
      tree:el.outerHTML.replace(/ onclick="[^"]*"/g,""),
      components:{bounds:[rect.x,rect.y,rect.width,rect.height], font:style.fontSize, color:style.color,
        background:style.backgroundColor,radius:style.borderRadius,gap:style.gap,
        icon:img.getAttribute("src"),iconSize:[img.width,img.height]}
    };
  }),
  async act(tab, action) {
    if (action !== "increment") throw Error("Unknown counter action");
    await tab.playwright.getByRole("button",{name:"Quantity"}).click({timeoutMs:3000});
    return "increment";
  },
  summarize(states) {
    return {consumedInput:{start:states[0].value}, assets:{icon:states[0].components.icon},
      observations:{logic:states.at(-1).value, interaction:states.map(s=>s.value),
                    tree:states.map(s=>s.tree), components:states.map(s=>s.components)}};
  }
};
