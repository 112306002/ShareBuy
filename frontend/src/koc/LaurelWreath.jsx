import React from 'react';

// KOC 頭像外圈的桂冠：左右兩枝從底部往上包住頭像，頂部留開口，葉片在枝條內外兩側交錯。
// 用 currentColor 上色（外層給 text-brand 等顏色）。viewBox 64×64，中間半徑約 18 的圓留給頭像。
const CENTER = 32;
// 從正上方順時針算的角度（右枝；左枝鏡像），越往上葉片越小
const OUTER_LEAVES = [156, 132, 108, 84, 60, 38];
const INNER_LEAVES = [144, 120, 96, 72, 50];

function leafTransform(angleDeg, side, radius, tilt) {
  const angle = side === 'right' ? angleDeg : 360 - angleDeg;
  const rad = (angle * Math.PI) / 180;
  const x = CENTER + radius * Math.sin(rad);
  const y = CENTER - radius * Math.cos(rad);
  // 先轉到枝條往上長的切線方向，外側葉往外偏、內側葉往內偏
  const tangent = side === 'right' ? angle - 90 : angle + 90;
  const lean = side === 'right' ? tilt : -tilt;
  return `translate(${x.toFixed(2)} ${y.toFixed(2)}) rotate(${(tangent + lean).toFixed(1)})`;
}

export default function LaurelWreath({ className = '' }) {
  return (
    <svg viewBox="0 0 64 64" className={className} aria-hidden="true" fill="currentColor" overflow="visible">
      {['left', 'right'].map((side) => (
        <g key={side}>
          <path
            d={side === 'right'
              ? 'M 33 59.8 A 27.8 27.8 0 0 0 49.5 11'
              : 'M 31 59.8 A 27.8 27.8 0 0 1 14.5 11'}
            fill="none"
            stroke="currentColor"
            strokeWidth="1.3"
            strokeLinecap="round"
          />
          {OUTER_LEAVES.map((angle, index) => {
            const scale = 1 - index * 0.07;
            return (
              <ellipse key={`o${angle}`} rx={2.1 * scale} ry={4.6 * scale}
                transform={leafTransform(angle, side, 30.2, 42)} />
            );
          })}
          {INNER_LEAVES.map((angle, index) => {
            const scale = 0.9 - index * 0.07;
            return (
              <ellipse key={`i${angle}`} rx={2 * scale} ry={4.3 * scale}
                transform={leafTransform(angle, side, 25.6, -38)} />
            );
          })}
        </g>
      ))}
    </svg>
  );
}
