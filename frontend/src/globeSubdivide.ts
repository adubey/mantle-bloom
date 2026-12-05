// Loop subdivision of the tessellated views' node mesh (TessellatedMap.tsx), so colour boundaries curve
// instead of following the node layout. Each level splits every triangle into four. New edge
// vertices sit on the unit sphere at the normalised edge midpoint. Per-vertex value channels
// take Loop's weights, which smooth them: a 0/1 glacier flag thresholded per pixel then gives
// a rounded edge rather than a staircase along mesh edges, and elevation shading no longer
// shows the triangles. The weights also move the original vertices' values and reach two
// vertices out (globeSurface.ts bounds its edge channels for this). Pure, no three.js.

export interface SubdivisionMesh {
  positions: Float32Array; // (V, 3) unit vectors
  triangles: Uint32Array; // (T, 3), outward winding
  channels: Float32Array[]; // each (V,)
}

// Levels to run for `vertexCount` vertices: as many as keep the result within `maxVertices`
// (each level roughly quadruples the count), at most `maxLevels`.
export function subdivisionLevels(vertexCount: number, maxVertices = 600_000, maxLevels = 2): number {
  let levels = 0;
  let count = vertexCount;
  while (levels < maxLevels && count > 0 && count * 4 <= maxVertices) {
    count *= 4;
    levels += 1;
  }
  return levels;
}

interface EdgeTable {
  a: Uint32Array; // smaller endpoint
  b: Uint32Array; // larger endpoint
  c: Int32Array; // vertex opposite the edge in its first triangle
  d: Int32Array; // ... and in its second, or -1 on a boundary
  ofTriangle: Uint32Array; // (T, 3): edges (v0,v1), (v1,v2), (v2,v0)
  count: number;
}

function buildEdges(triangles: Uint32Array, vertexCount: number): EdgeTable {
  const triangleCount = triangles.length / 3;
  const capacity = triangles.length; // at most one new edge per triangle side
  const table: EdgeTable = {
    a: new Uint32Array(capacity),
    b: new Uint32Array(capacity),
    c: new Int32Array(capacity),
    d: new Int32Array(capacity).fill(-1),
    ofTriangle: new Uint32Array(triangles.length),
    count: 0,
  };
  const index = new Map<number, number>();
  for (let t = 0; t < triangleCount; t++) {
    for (let side = 0; side < 3; side++) {
      const p = triangles[t * 3 + side];
      const q = triangles[t * 3 + ((side + 1) % 3)];
      const opposite = triangles[t * 3 + ((side + 2) % 3)];
      const lo = Math.min(p, q);
      const hi = Math.max(p, q);
      const key = lo * vertexCount + hi;
      let e = index.get(key);
      if (e === undefined) {
        e = table.count++;
        index.set(key, e);
        table.a[e] = lo;
        table.b[e] = hi;
        table.c[e] = opposite;
      } else {
        table.d[e] = opposite;
      }
      table.ofTriangle[t * 3 + side] = e;
    }
  }
  return table;
}

function subdividePositions(positions: Float32Array, edges: EdgeTable, vertexCount: number): Float32Array {
  const out = new Float32Array((vertexCount + edges.count) * 3);
  out.set(positions.subarray(0, vertexCount * 3));
  for (let e = 0; e < edges.count; e++) {
    const a = edges.a[e] * 3;
    const b = edges.b[e] * 3;
    const x = positions[a] + positions[b];
    const y = positions[a + 1] + positions[b + 1];
    const z = positions[a + 2] + positions[b + 2];
    const length = Math.hypot(x, y, z) || 1;
    const o = (vertexCount + e) * 3;
    out[o] = x / length;
    out[o + 1] = y / length;
    out[o + 2] = z / length;
  }
  return out;
}

function subdivideLoop(values: Float32Array, edges: EdgeTable, vertexCount: number): Float32Array {
  const out = new Float32Array(vertexCount + edges.count);
  const neighbourSum = new Float64Array(vertexCount);
  const degree = new Uint32Array(vertexCount);
  for (let e = 0; e < edges.count; e++) {
    const a = edges.a[e];
    const b = edges.b[e];
    neighbourSum[a] += values[b];
    neighbourSum[b] += values[a];
    degree[a] += 1;
    degree[b] += 1;
    const d = edges.d[e];
    out[vertexCount + e] = d < 0
      ? 0.5 * (values[a] + values[b])
      : 0.375 * (values[a] + values[b]) + 0.125 * (values[edges.c[e]] + values[d]);
  }
  for (let v = 0; v < vertexCount; v++) {
    const n = degree[v];
    if (n === 0) {
      out[v] = values[v];
      continue;
    }
    const beta = n === 3 ? 3 / 16 : 3 / (8 * n);
    out[v] = (1 - n * beta) * values[v] + beta * neighbourSum[v];
  }
  return out;
}

function subdivideTriangles(triangles: Uint32Array, edges: EdgeTable, vertexCount: number): Uint32Array {
  const out = new Uint32Array(triangles.length * 4);
  for (let t = 0, o = 0; t < triangles.length; t += 3, o += 12) {
    const m01 = vertexCount + edges.ofTriangle[t];
    const m12 = vertexCount + edges.ofTriangle[t + 1];
    const m20 = vertexCount + edges.ofTriangle[t + 2];
    // Three corner triangles, then the middle one; all keep the parent's winding.
    out[o] = triangles[t];
    out[o + 1] = m01;
    out[o + 2] = m20;
    out[o + 3] = m01;
    out[o + 4] = triangles[t + 1];
    out[o + 5] = m12;
    out[o + 6] = m20;
    out[o + 7] = m12;
    out[o + 8] = triangles[t + 2];
    out[o + 9] = m01;
    out[o + 10] = m12;
    out[o + 11] = m20;
  }
  return out;
}

// One level of Loop subdivision: V + E vertices (the originals first, in order) and 4T triangles.
export function loopSubdivide(mesh: SubdivisionMesh): SubdivisionMesh {
  const vertexCount = mesh.positions.length / 3;
  const edges = buildEdges(mesh.triangles, vertexCount);
  return {
    positions: subdividePositions(mesh.positions, edges, vertexCount),
    triangles: subdivideTriangles(mesh.triangles, edges, vertexCount),
    channels: mesh.channels.map((values) => subdivideLoop(values, edges, vertexCount)),
  };
}

export function subdivide(mesh: SubdivisionMesh, levels: number): SubdivisionMesh {
  let out = mesh;
  for (let level = 0; level < levels; level++) out = loopSubdivide(out);
  return out;
}
