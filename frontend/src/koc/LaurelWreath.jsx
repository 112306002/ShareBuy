import React from 'react';

// KOC 頭像外圈的桂冠：左右兩枝從底部往上包住頭像，頂部留開口，葉片在枝條內外兩側交錯。
// 用 currentColor 上色（外層給 text-brand 等顏色）。viewBox 64×64，中間半徑 24 的圓留給頭像
// （40px 頭像配 54px 的桂冠，葉片剛好貼著頭像外緣）。
const CENTER = 32;
const STEM_RADIUS = 28.3;
// 從正上方順時針算的角度（右枝；左枝鏡像），越往上葉片越小
const OUTER_LEAVES = [158, 136, 114, 92, 70, 48];
const INNER_LEAVES = [147, 125, 103, 81, 59];
const STEM_START = 172;
const STEM_END = 44;

function point(angleDeg, radius) {
  const rad = (angleDeg * Math.PI) / 180;
  return [CENTER + radius * Math.sin(rad), CENTER - radius * Math.cos(rad)];
}

function leafTransform(angleDeg, side, radius, tilt) {
  const angle = side === 'right' ? angleDeg : 360 - angleDeg;
  const [x, y] = point(angle, radius);
  // 先轉到枝條往上長的切線方向，外側葉往外偏、內側葉往內偏
  const tangent = side === 'right' ? angle - 90 : angle + 90;
  const lean = side === 'right' ? tilt : -tilt;
  return `translate(${x.toFixed(2)} ${y.toFixed(2)}) rotate(${(tangent + lean).toFixed(1)})`;
}

function stemPath(side) {
  const mirror = (angle) => (side === 'right' ? angle : 360 - angle);
  const [x0, y0] = point(mirror(STEM_START), STEM_RADIUS);
  const [x1, y1] = point(mirror(STEM_END), STEM_RADIUS);
  const sweep = side === 'right' ? 0 : 1;
  return `M ${x0.toFixed(2)} ${y0.toFixed(2)} A ${STEM_RADIUS} ${STEM_RADIUS} 0 0 ${sweep} ${x1.toFixed(2)} ${y1.toFixed(2)}`;
}

export default function LaurelWreath({ className = '' }) {
  return (
    <svg viewBox="0 0 64 64" className={className} aria-hidden="true" fill="currentColor" overflow="visible">
      {['left', 'right'].map((side) => (
        <g key={side}>
          <path d={stemPath(side)} fill="none" stroke="currentColor" strokeWidth="1.1" strokeLinecap="round" />
          {OUTER_LEAVES.map((angle, index) => {
            const scale = 1 - index * 0.06;
            return (
              <ellipse key={`o${angle}`} rx={1.7 * scale} ry={3.6 * scale}
                transform={leafTransform(angle, side, 30.2, 40)} />
            );
          })}
          {INNER_LEAVES.map((angle, index) => {
            const scale = 0.92 - index * 0.06;
            return (
              <ellipse key={`i${angle}`} rx={1.5 * scale} ry={3.2 * scale}
                transform={leafTransform(angle, side, 26.6, -36)} />
            );
          })}
        </g>
      ))}
    </svg>
  );
}
