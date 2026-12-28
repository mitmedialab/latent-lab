// The vertex and fragment shaders below are modified copies of deck.gl's
// IconLayer shaders (an outline colour and rounded corners are added).
// deck.gl is MIT licensed, Copyright (c) vis.gl contributors —
// https://github.com/visgl/deck.gl. See NOTICE at the repository root.
import { IconLayer } from '@deck.gl/layers';
import { UNIT } from '@deck.gl/core';
import type { IconLayerProps } from '@deck.gl/layers';
import type { Accessor } from '@deck.gl/core';

const roundedIconExtraUniformBlock = `\
uniform roundedIconUniforms {
  float borderWidth;
  float cornerRadius;
} roundedIcon;
`;

const roundedIconExtraUniforms = {
    name: 'roundedIcon',
    vs: roundedIconExtraUniformBlock,
    fs: roundedIconExtraUniformBlock,
    uniformTypes: {
        borderWidth: 'f32' as const,
        cornerRadius: 'f32' as const,
    },
};

// Vertex shader - same as default but also passes border color
const vs = `\
#version 300 es
#define SHADER_NAME rounded-icon-layer-vertex-shader
in vec2 positions;
in vec3 instancePositions;
in vec3 instancePositions64Low;
in float instanceSizes;
in float instanceAngles;
in vec4 instanceColors;
in vec3 instancePickingColors;
in vec4 instanceIconFrames;
in float instanceColorModes;
in vec2 instanceOffsets;
in vec2 instancePixelOffset;
in vec4 instanceBorderColors;

out float vColorMode;
out vec4 vColor;
out vec2 vTextureCoords;
out vec2 uv;
out vec4 vBorderColor;
out vec2 vIconSize;

vec2 rotate_by_angle(vec2 vertex, float angle) {
  float angle_radian = angle * PI / 180.0;
  float cos_angle = cos(angle_radian);
  float sin_angle = sin(angle_radian);
  mat2 rotationMatrix = mat2(cos_angle, -sin_angle, sin_angle, cos_angle);
  return rotationMatrix * vertex;
}

void main(void) {
  geometry.worldPosition = instancePositions;
  geometry.uv = positions;
  geometry.pickingColor = instancePickingColors;
  uv = positions;
  vBorderColor = instanceBorderColors;

  vec2 iconSize = instanceIconFrames.zw;
  vIconSize = iconSize;
  float sizePixels = clamp(
    project_size_to_pixel(instanceSizes * icon.sizeScale, icon.sizeUnits),
    icon.sizeMinPixels, icon.sizeMaxPixels
  );
  float maxDim = max(iconSize.x, iconSize.y);
  float instanceScale = maxDim == 0.0 ? 0.0 : sizePixels / maxDim;

  vec2 pixelOffset = positions / 2.0 * iconSize + instanceOffsets;
  pixelOffset = rotate_by_angle(pixelOffset, instanceAngles) * instanceScale;
  pixelOffset += instancePixelOffset;
  pixelOffset.y *= -1.0;

  if (icon.billboard) {
    gl_Position = project_position_to_clipspace(instancePositions, instancePositions64Low, vec3(0.0), geometry.position);
    DECKGL_FILTER_GL_POSITION(gl_Position, geometry);
    vec3 offset = vec3(pixelOffset, 0.0);
    DECKGL_FILTER_SIZE(offset, geometry);
    gl_Position.xy += project_pixel_size_to_clipspace(offset.xy);
  } else {
    vec3 offset_common = vec3(project_pixel_size(pixelOffset), 0.0);
    DECKGL_FILTER_SIZE(offset_common, geometry);
    gl_Position = project_position_to_clipspace(instancePositions, instancePositions64Low, offset_common, geometry.position);
    DECKGL_FILTER_GL_POSITION(gl_Position, geometry);
  }

  vTextureCoords = mix(
    instanceIconFrames.xy,
    instanceIconFrames.xy + iconSize,
    (positions.xy + 1.0) / 2.0
  ) / icon.iconsTextureDim;

  vColor = instanceColors;
  DECKGL_FILTER_COLOR(vColor, geometry);
  vColorMode = instanceColorModes;
}
`;

// Fragment shader with rounded corners and border
const fs = `\
#version 300 es
#define SHADER_NAME rounded-icon-layer-fragment-shader
precision highp float;

uniform sampler2D iconsTexture;

in float vColorMode;
in vec4 vColor;
in vec2 vTextureCoords;
in vec2 uv;
in vec4 vBorderColor;
in vec2 vIconSize;

out vec4 fragColor;

// Signed distance to a rounded rectangle centered at origin
// p: point, b: half-size, r: corner radius
float roundedBoxSDF(vec2 p, vec2 b, float r) {
  vec2 d = abs(p) - b + vec2(r);
  return length(max(d, 0.0)) + min(max(d.x, d.y), 0.0) - r;
}

void main(void) {
  geometry.uv = uv;

  // uv ranges from -1 to 1, convert to 0..1
  vec2 uvNorm = (uv + 1.0) / 2.0;

  // Corner radius and border width as fraction of shorter dimension
  float radius = roundedIcon.cornerRadius;
  float border = roundedIcon.borderWidth;

  // Scale UV to aspect-ratio-corrected space.  Normalise by the *longer*
  // dimension so that 1 SDF-unit == sizePixels on screen (deck.gl scales
  // icons so maxDim -> sizePixels).  This keeps border width and corner
  // radius visually identical across thumbnails of different aspect ratios.
  float maxDim = max(vIconSize.x, vIconSize.y);
  vec2 aspect = vIconSize / max(maxDim, 1.0);

  vec2 p = (uvNorm - 0.5) * aspect;
  vec2 halfSize = aspect * 0.5;

  float dist = roundedBoxSDF(p, halfSize, radius);

  // Discard pixels outside the rounded rect (with small AA band)
  float aa = 0.005;
  if (dist > aa) {
    discard;
  }

  // Sample the texture
  vec4 texColor = texture(iconsTexture, vTextureCoords);
  vec3 color = mix(texColor.rgb, vColor.rgb, vColorMode);
  float a = texColor.a * layer.opacity * vColor.a;

  // Border region: where dist is between -border and 0
  float borderEdge = smoothstep(-border - aa, -border + aa, dist);
  // Outer edge anti-aliasing
  float outerEdge = 1.0 - smoothstep(-aa, aa, dist);

  // Mix border color in the border band
  // vBorderColor is already normalized to 0..1 by unorm8 attribute type
  vec3 borderRgb = vBorderColor.rgb;
  float borderA = vBorderColor.a;

  // Final color: interior texture blended with border in border region
  vec3 finalColor = mix(color, borderRgb, borderEdge * borderA);
  float finalAlpha = mix(a, borderA * layer.opacity, borderEdge * borderA);
  finalAlpha *= outerEdge;

  if (finalAlpha < icon.alphaCutoff) {
    discard;
  }

  fragColor = vec4(finalColor, finalAlpha);
  DECKGL_FILTER_COLOR(fragColor, geometry);
}
`;

export type RoundedIconLayerProps<DataT = unknown> = IconLayerProps<DataT> & {
    getBorderColor?: Accessor<DataT, number[]>;
    borderWidth?: number;
    cornerRadius?: number;
};

const defaultProps = {
    getBorderColor: { type: 'accessor' as const, value: [255, 255, 255, 255] },
    borderWidth: { type: 'number' as const, value: 0.04 },
    cornerRadius: { type: 'number' as const, value: 0.08 },
};

export default class RoundedIconLayer<
    DataT = any,
    ExtraPropsT extends Record<string, unknown> = Record<string, never>,
> extends IconLayer<DataT, ExtraPropsT & { getBorderColor?: Accessor<DataT, number[]>; borderWidth?: number; cornerRadius?: number }> {
    static layerName = 'RoundedIconLayer';
    static defaultProps = {
        ...IconLayer.defaultProps,
        ...defaultProps,
    };

    getShaders() {
        const shaders = super.getShaders();
        return {
            ...shaders,
            vs,
            fs,
            modules: [...(shaders.modules || []), roundedIconExtraUniforms],
        };
    }

    initializeState() {
        super.initializeState();
        const attributeManager = this.getAttributeManager();
        if (attributeManager) {
            attributeManager.addInstanced({
                instanceBorderColors: {
                    size: 4,
                    type: 'unorm8' as const,
                    transition: true,
                    accessor: 'getBorderColor',
                    defaultValue: [255, 255, 255, 255],
                },
            });
        }
    }

    draw({ uniforms }: { uniforms: Record<string, unknown> }) {
        const {
            sizeScale,
            sizeMinPixels,
            sizeMaxPixels,
            sizeUnits,
            billboard,
            alphaCutoff,
            borderWidth,
            cornerRadius,
        } = this.props as any;
        const { iconManager } = this.state;
        const iconsTexture = (iconManager as any).getTexture();
        if (iconsTexture) {
            const model = this.state.model as any;
            model.shaderInputs.setProps({
                icon: {
                    iconsTexture,
                    iconsTextureDim: [iconsTexture.width, iconsTexture.height],
                    sizeUnits: UNIT[sizeUnits as keyof typeof UNIT],
                    sizeScale,
                    sizeMinPixels,
                    sizeMaxPixels,
                    billboard,
                    alphaCutoff,
                },
                roundedIcon: {
                    borderWidth: borderWidth ?? 0.04,
                    cornerRadius: cornerRadius ?? 0.08,
                },
            });
            model.draw(this.context.renderPass);
        }
    }
}
