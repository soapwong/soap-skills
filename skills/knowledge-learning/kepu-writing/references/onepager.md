# 信息图 / 一图看懂（阶段 4）

用户说"生成一张图""不要 html"时，**HTML 只是源文件，PNG 才是交付物**。

## 一、固定画布，不要响应式

信息图是印刷品思维：先定画布，再排版。响应式会让排版在不同宽度下崩掉。

```html
<style>
  html,body{margin:0;padding:0;background:#e8e4df}
  .page{
    width:1200px;height:1800px;   /* 固定尺寸，不写 min-height */
    margin:0 auto;box-sizing:border-box;
    background:#faf6f3;           /* 纸色，不要纯白 */
    padding:64px 72px;
    display:flex;flex-direction:column;
  }
</style>
```

**比例**：1200×1800（2:3）适合手机竖屏长图；1200×2000 适合内容多的。

## 二、配色

- 主色一个、辅色两三个、点缀一个金色系（`#c9a227`）。不要超过 5 个色。
- 纸色用米白（`#faf6f3`）比纯白柔和，也不刺眼。
- 深绿系：`#1c5a4a` / `#3f8a76` / `#8fb9aa`
- 深红系：`#7d2a26` / `#8f2f2a` / `#b2503c` / `#cf8f79`
- **深色块上的字用白，浅色块上的字必须改成深色**（见下方坑 2）。

## 三、结构

一页图按"钩子 → 3–5 个区块 → 结论"排，区块之间用细分隔线，不要用卡片阴影堆叠。

```
┌─ 眉标（专题名 / 期数）
├─ 主标题（判断句，占两行以内）
├─ 副标题（一句解释，灰色）
├─ 区块 1：核心目标（大字数字 + 一句翻译）
├─ 区块 2：规则阶梯（横向或纵向排列的层级）
├─ 区块 3：反直觉点（反色块，视觉最重）
├─ 区块 4：引用卡片（原话金句）
└─ 页脚（来源 / 免责）
```

**留白要均匀**：底部不要出现大片空白（说明内容不够，回去补一个区块或压缩间距），也不要为了填满而拉大行距。

## 四、出图命令

```bash
"/c/Program Files/Google/Chrome/Application/chrome.exe" \
  --headless=new --disable-gpu --hide-scrollbars \
  --force-device-scale-factor=2 \
  --window-size=1200,1800 \
  --screenshot="out.png" \
  "file:///C:/path/to/onepager.html"
```

- `--force-device-scale-factor=2` → 输出 2400×3600，手机上看不糊。
- `--window-size` 必须和 `.page` 的宽高一致，否则会被裁或留边。
- `--hide-scrollbars` 必加。
- 路径用 `file:///` + 正斜杠。

macOS / Linux 换成对应 chrome 路径；找不到就用 `which google-chrome || which chromium`。

## 五、常见坑

1. **中文引号断行**：`"差价不是目的。"` 后面接长句，会在引号后孤零零断行。→ 手动 `<br>` 拆成两行，或给引用块加 `word-break:keep-all`。
2. **浅色条上的白字看不清**：`.g3` 这类浅底区块，必须显式覆盖文字色 `color:#4a1f1c !important`，别指望继承。
3. **字体**：写死 `font-family:"Noto Serif SC","Source Han Serif SC","Microsoft YaHei",serif`，不要只写 `sans-serif`（中文会掉到默认宋体，粗细不对）。
4. **数字与中文混排**：数字用 `font-feature-settings:"tnum"`，否则会跳动。
5. **交付前必须看图**：用 Read/ViewImage 打开 PNG 检查一遍断行、对比度、底部空白。截图成功 ≠ 排版正确。

## 六、验收

- [ ] 尺寸是 2400×3600（或按 scale 倍数的偶数）
- [ ] 主标题是判断句，不是名词短语
- [ ] 每个数字旁边有中文翻译
- [ ] 所有文字在所属底色上对比度足够
- [ ] 没有孤字、孤行、跨行的破折号
- [ ] 底部留白与顶部相当
- [ ] 页脚有来源与免责
