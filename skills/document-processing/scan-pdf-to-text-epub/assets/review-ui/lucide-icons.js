(function (global) {
  "use strict";

  var ICON_PATHS = {
    "arrow-right": [
      ["path", { "d": "M5 12h14" }],
      ["path", { "d": "m12 5 7 7-7 7" }]
    ],
    "check": [["path", { "d": "M20 6 9 17l-5-5" }]],
    "chevron-down": [["path", { "d": "m6 9 6 6 6-6" }]],
    "chevron-left": [["path", { "d": "m15 18-6-6 6-6" }]],
    "chevron-right": [["path", { "d": "m9 18 6-6-6-6" }]],
    "chevron-up": [["path", { "d": "m18 15-6-6-6 6" }]],
    "crop": [
      ["path", { "d": "M6 2v14a2 2 0 0 0 2 2h14" }],
      ["path", { "d": "M18 22V8a2 2 0 0 0-2-2H2" }]
    ],
    "download": [
      ["path", { "d": "M12 15V3" }],
      ["path", { "d": "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" }],
      ["path", { "d": "m7 10 5 5 5-5" }]
    ],
    "file-text": [
      ["path", { "d": "M6 22a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h8a2.4 2.4 0 0 1 1.704.706l3.588 3.588A2.4 2.4 0 0 1 20 8v12a2 2 0 0 1-2 2z" }],
      ["path", { "d": "M14 2v5a1 1 0 0 0 1 1h5" }],
      ["path", { "d": "M10 9H8" }],
      ["path", { "d": "M16 13H8" }],
      ["path", { "d": "M16 17H8" }]
    ],
    "image": [
      ["rect", { "width": "18", "height": "18", "x": "3", "y": "3", "rx": "2", "ry": "2" }],
      ["circle", { "cx": "9", "cy": "9", "r": "2" }],
      ["path", { "d": "m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21" }]
    ],
    "move": [
      ["path", { "d": "M12 2v20" }],
      ["path", { "d": "m15 19-3 3-3-3" }],
      ["path", { "d": "m19 9 3 3-3 3" }],
      ["path", { "d": "M2 12h20" }],
      ["path", { "d": "m5 9-3 3 3 3" }],
      ["path", { "d": "m9 5 3-3 3 3" }]
    ],
    "plus": [
      ["path", { "d": "M5 12h14" }],
      ["path", { "d": "M12 5v14" }]
    ],
    "save": [
      ["path", { "d": "M15.2 3a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z" }],
      ["path", { "d": "M17 21v-7a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v7" }],
      ["path", { "d": "M7 3v4a1 1 0 0 0 1 1h7" }]
    ],
    "scan": [
      ["path", { "d": "M3 7V5a2 2 0 0 1 2-2h2" }],
      ["path", { "d": "M17 3h2a2 2 0 0 1 2 2v2" }],
      ["path", { "d": "M21 17v2a2 2 0 0 1-2 2h-2" }],
      ["path", { "d": "M7 21H5a2 2 0 0 1-2-2v-2" }]
    ],
    "square-dashed": [
      ["path", { "d": "M5 3a2 2 0 0 0-2 2" }],
      ["path", { "d": "M19 3a2 2 0 0 1 2 2" }],
      ["path", { "d": "M21 19a2 2 0 0 1-2 2" }],
      ["path", { "d": "M5 21a2 2 0 0 1-2-2" }],
      ["path", { "d": "M9 3h1" }],
      ["path", { "d": "M9 21h1" }],
      ["path", { "d": "M14 3h1" }],
      ["path", { "d": "M14 21h1" }],
      ["path", { "d": "M3 9v1" }],
      ["path", { "d": "M21 9v1" }],
      ["path", { "d": "M3 14v1" }],
      ["path", { "d": "M21 14v1" }]
    ],
    "table-2": [["path", { "d": "M9 3H5a2 2 0 0 0-2 2v4m6-6h10a2 2 0 0 1 2 2v4M9 3v18m0 0h10a2 2 0 0 0 2-2V9M9 21H5a2 2 0 0 1-2-2V9m0 0h18" }]],
    "trash-2": [
      ["path", { "d": "M10 11v6" }],
      ["path", { "d": "M14 11v6" }],
      ["path", { "d": "M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" }],
      ["path", { "d": "M3 6h18" }],
      ["path", { "d": "M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" }]
    ],
    "undo-2": [
      ["path", { "d": "M9 14 4 9l5-5" }],
      ["path", { "d": "M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5a5.5 5.5 0 0 1-5.5 5.5H11" }]
    ],
    "x": [
      ["path", { "d": "M18 6 6 18" }],
      ["path", { "d": "m6 6 12 12" }]
    ],
    "zoom-in": [
      ["circle", { "cx": "11", "cy": "11", "r": "8" }],
      ["line", { "x1": "21", "x2": "16.65", "y1": "21", "y2": "16.65" }],
      ["line", { "x1": "11", "x2": "11", "y1": "8", "y2": "14" }],
      ["line", { "x1": "8", "x2": "14", "y1": "11", "y2": "11" }]
    ],
    "zoom-out": [
      ["circle", { "cx": "11", "cy": "11", "r": "8" }],
      ["line", { "x1": "21", "x2": "16.65", "y1": "21", "y2": "16.65" }],
      ["line", { "x1": "8", "x2": "14", "y1": "11", "y2": "11" }]
    ]
  };

  function escapeAttribute(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/"/g, "&quot;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function html(name, attributes) {
    var paths = ICON_PATHS[name] || ICON_PATHS.image;
    var attrs = attributes || {};
    var width = attrs.width || 16;
    var height = attrs.height || 16;
    var className = attrs.className || "review-icon";
    var svgAttrs = [
      'class="' + escapeAttribute(className) + '"',
      'width="' + escapeAttribute(width) + '"',
      'height="' + escapeAttribute(height) + '"',
      'viewBox="0 0 24 24"',
      'fill="none"',
      'stroke="currentColor"',
      'stroke-width="2"',
      'stroke-linecap="round"',
      'stroke-linejoin="round"',
      'aria-hidden="true"',
      'focusable="false"'
    ];
    return "<svg " + svgAttrs.join(" ") + ">" + paths.map(function (item) {
      var tag = item[0];
      var values = item[1];
      var serialized = Object.keys(values).map(function (key) {
        return key + '="' + escapeAttribute(values[key]) + '"';
      }).join(" ");
      return "<" + tag + " " + serialized + "></" + tag + ">";
    }).join("") + "</svg>";
  }

  function replace(root) {
    var scope = root || document;
    scope.querySelectorAll("[data-icon]").forEach(function (placeholder) {
      var iconName = placeholder.getAttribute("data-icon");
      var icon = document.createElement("span");
      icon.innerHTML = html(iconName);
      var svg = icon.firstElementChild;
      if (svg) {
        placeholder.replaceWith(svg);
      }
    });
  }

  global.ReviewIcons = {
    ICON_PATHS: ICON_PATHS,
    html: html,
    replace: replace
  };
}(window));
