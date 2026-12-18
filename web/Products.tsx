import { useId } from "react"

/** Self-contained catalogue artwork. No remote images are loaded by the training site. */
export function ProductArt({ sku }: { sku: string }) {
  const key = useId().replace(/:/g, "")
  const paint = (id: string) => "url(#" + key + id + ")"
  const graphite = paint("dark"),
    alloy = paint("metal"),
    linen = paint("linen"),
    tangerine = paint("sun"),
    mesh = paint("mesh")
  const cup = (x: number, y: number, angle: number) => (
    <g transform={`translate(${x} ${y}) rotate(${angle})`}>
      <rect x="-36" y="-49" width="56" height="101" rx="26" fill="#222326" />
      <rect
        x="-30"
        y="-50"
        width="56"
        height="100"
        rx="25"
        fill={graphite}
        stroke="#242526"
        strokeWidth="2"
      />
      {Array.from({ length: 13 }, (_, i) => (
        <path key={i} d={`M-26 ${i * 6 - 38}l9 1`} stroke="#fff" opacity=".08" />
      ))}
      <rect x="-12" y="-47" width="51" height="92" rx="25" fill={alloy} />
      <rect x="-8" y="-45" width="50" height="89" rx="24" fill={graphite} />
      <rect x="0" y="-39" width="40" height="78" rx="20" fill="#373a3d" stroke="#65676a" />
      <path d="M12 0l6-8 5 7 5-7" stroke="#bfc2c0" strokeWidth="2" fill="none" />
      <rect x="7" y="41" rx="1" width="12" height="2" fill="#111" />
    </g>
  )
  return (
    <svg viewBox="0 0 340 260" role="img" aria-label="Иллюстрация товара" className="productArt">
      <defs>
        {Object.entries({
          dark: ["#292d31", "#50555a", "#191c20"],
          metal: ["#858786", "#f4f3f1", "#9fa09d"],
          linen: ["#dbd3c4", "#fffaf2", "#c8c0b5"],
          sun: ["#9e441d", "#ffae54", "#dd6424"],
          sage: ["#56635b", "#a9b5a5", "#778675"],
        }).map(([name, colors]) => (
          <linearGradient key={name} id={key + name} x2=".95" y2=".38">
            <stop stopColor={colors[0]} />
            <stop offset=".34" stopColor={colors[1]} />
            <stop offset="1" stopColor={colors[2]} />
          </linearGradient>
        ))}
        <pattern id={key + "mesh"} width="4" height="4" patternUnits="userSpaceOnUse">
          <circle cx="2" cy="2" r="1" fill="#1b241f" opacity=".4" />
        </pattern>
        <filter id={key + "blur"} x="-40%" y="-200%" width="180%" height="500%">
          <feGaussianBlur stdDeviation="8" />
        </filter>
      </defs>
      <ellipse
        cx="176"
        cy="221"
        rx={sku === "lamp" ? 53 : 90}
        ry="10"
        opacity=".23"
        filter={paint("blur")}
        fill="#3c3028"
      />
      {sku === "wave" && (
        <g transform="rotate(-20 170 128)">
          {cup(116, 166, 19)}
          <path
            d="M90 143C60 6 258-30 262 121L260 161"
            stroke="#16181c"
            fill="none"
            strokeWidth="21"
            strokeLinecap="round"
          />
          <path
            d="M89 142C62 3 260-32 262 119L260 161"
            stroke={graphite}
            fill="none"
            strokeWidth="17"
            strokeLinecap="round"
          />
          <path d="M80 120C78 15 207-13 251 69" stroke="#83868a" fill="none" strokeWidth="2" />
          <path
            d="M102 146L91 111 M249 154L260 111"
            stroke={alloy}
            strokeWidth="13"
            strokeLinecap="round"
          />
          {cup(230, 176, -10)}
          <path d="M261 113Q271 168 252 185" stroke="#71767b" strokeWidth="4" fill="none" />
        </g>
      )}
      {sku === "key" && (
        <g transform="translate(22 92) rotate(-13 146 48) skewX(15) scale(.93 .9)">
          <rect y="6" width="286" height="120" rx="9" fill="#99938a" />
          <rect width="286" height="120" rx="9" fill={linen} />
          {Array.from({ length: 6 }, (_, r) =>
            Array.from({ length: 15 }, (_, c) => {
              const x = 9 + c * 18,
                y = 7 + r * 18,
                w = r === 5 && c === 4 ? 106 : 16
              if (r === 5 && c > 4 && c < 10) return null
              return (
                <g key={r + "-" + c}>
                  <rect x={x} y={y + 2} width={w} height="16" rx="3" fill="#8e877e" />
                  <rect
                    x={x}
                    y={y}
                    width={w}
                    height="15"
                    rx="3"
                    fill={
                      (c === 14 && r === 3) || (!r && !c)
                        ? "#d46324"
                        : r === 0 || c === 14
                          ? "#bcbdb8"
                          : "#fbfaf5"
                    }
                  />
                  <rect x={x + 3} y={y + 3} width="3" height="2" fill="#76746f" opacity=".7" />
                </g>
              )
            }),
          )}
        </g>
      )}
      {sku === "lamp" && (
        <g>
          <ellipse cx="183" cy="215" rx="58" ry="12" fill="#904019" />
          <ellipse cx="183" cy="210" rx="58" ry="12" fill={tangerine} />
          <path
            d="M179 210L230 101Q235 91 225 86L150 49"
            stroke="#8e411e"
            strokeWidth="12"
            fill="none"
          />
          <path d="M177 210L227 101Q232 91 222 86L148 49" stroke="#f08c3d" strokeWidth="7" fill="none" />
          <circle cx="225" cy="94" r="11" fill={graphite} />
          <circle cx="225" cy="94" r="5" fill="#ffb267" />
          <g transform="rotate(32 123 84)">
            <rect x="106" y="16" width="33" height="60" rx="14" fill={graphite} />
            <path d="M65 100Q75 34 122 38Q171 34 180 100Z" fill={tangerine} />
            <ellipse cx="122" cy="100" rx="58" ry="10" fill="#ffefc2" stroke="#c96022" strokeWidth="3" />
          </g>
        </g>
      )}
      {sku === "orb" && (
        <g>
          <rect x="91" y="49" width="158" height="171" rx="62" fill={paint("sage")} />
          <ellipse cx="170" cy="61" rx="56" ry="19" fill="#657669" />
          <ellipse cx="170" cy="61" rx="47" ry="15" fill="#96a48e" />
          <rect x="91" y="81" width="158" height="132" rx="48" fill={mesh} />
          <circle cx="170" cy="153" r="17" fill="#384b41" />
          <path d="M162 156l5-9 5 9 5-9" fill="none" stroke="#e1eadc" strokeWidth="2" />
          <path d="M146 61h9m27 0h9m-4-4v8" stroke="#f3f2ea" strokeWidth="2" />
        </g>
      )}
      {sku === "point" && (
        <g transform="rotate(29 170 126)">
          <rect x="111" y="28" width="119" height="194" rx="59" fill="#aaa294" />
          <rect x="106" y="25" width="118" height="192" rx="59" fill={linen} />
          <path d="M165 26v77" stroke="#a1978b" />
          <rect x="157" y="52" width="16" height="40" rx="8" fill="#9d9487" />
          <rect x="159" y="54" width="11" height="31" rx="5" fill={graphite} />
          <path d="M160 175h12" stroke="#a2998a" strokeWidth="4" />
        </g>
      )}
      {sku === "hub" && (
        <g transform="rotate(-20 168 136)">
          <path d="M215 96 C300 81 291 27 211 31 H136" stroke="#343439" strokeWidth="10" fill="none" />
          <rect x="104" y="22" width="52" height="19" fill={graphite} rx="6" />
          <rect x="91" y="25" width="15" height="13" rx="3" fill={alloy} />
          <rect x="65" y="94" width="211" height="99" rx="16" fill="#595959" />
          <rect x="65" y="83" width="211" height="94" rx="16" fill={alloy} />
          <text x="169" y="136" fill="#777" textAnchor="middle" fontSize="13">
            LINK
          </text>
          {[93, 139, 186, 225].map((x) => (
            <rect x={x} y="181" width="28" height="7" rx="2" fill="#111" key={x} />
          ))}
        </g>
      )}
      {sku === "pad" && (
        <g transform="translate(8 102) rotate(-15) skewX(17)">
          <rect x="0" y="4" width="260" height="127" rx="12" fill="#222" />
          <rect width="260" height="127" rx="12" fill={graphite} />
          <rect
            width="250"
            height="117"
            x="5"
            y="5"
            rx="9"
            fill={mesh}
            stroke="#919393"
            strokeDasharray="2 2"
          />
          <path d="M221 108h22" stroke="#ccc" strokeWidth="3" />
        </g>
      )}
      {sku === "case" && (
        <g transform="rotate(-14 170 125)">
          <path d="M256 100q74 7 14 55" stroke="#723523" strokeWidth="15" fill="none" />
          <rect x="58" y="63" width="224" height="149" rx="36" fill="#793b2d" />
          <rect x="53" y="54" width="224" height="148" rx="36" fill="#c56240" />
          <rect x="55" y="55" width="219" height="144" rx="32" fill={mesh} opacity=".35" />
          <path d="M54 112H276" stroke="#632d20" strokeWidth="7" />
          <rect x="86" y="109" width="10" height="31" rx="3" fill={alloy} />
          <rect x="190" y="151" width="55" height="19" rx="3" fill="#eac4a9" />
        </g>
      )}
    </svg>
  )
}
