#include <metal_stdlib>
using namespace metal;

// The host dispatches full groups of 256. Padding participates in every
// collective and contributes zero, including in the last group.
kernel void scanLines(device const uchar *input [[buffer(0)]],
                      device uint *prefix [[buffer(1)]],
                      device uint *totals [[buffer(2)]],
                      constant uint2 &params [[buffer(3)]],
                      uint i [[thread_position_in_grid]],
                      uint group [[threadgroup_position_in_grid]],
                      uint lane [[thread_index_in_simdgroup]],
                      uint simd [[simdgroup_index_in_threadgroup]],
                      uint width [[threads_per_simdgroup]],
                      uint count [[simdgroups_per_threadgroup]]) {
    uint value = 0;
    if (i < params.x) {
        // Line numbers start at 1, and the last entry describes EOF.
        if (params.y) value = i == 0 || input[i - 1] == '\n';
        else value = reinterpret_cast<device const uint *>(input)[i];
    }

    threadgroup uint sums[16];
    uint local = simd_prefix_inclusive_sum(value);
    if (lane == width - 1) sums[simd] = local;
    threadgroup_barrier(mem_flags::mem_threadgroup);

    // Each SIMD group scans the same small set of subtotals. The host
    // checks that they fit in one SIMD group and in the scratch array.
    uint bases = simd_prefix_exclusive_sum(lane < count ? sums[lane] : 0u);
    uint result = simd_broadcast(bases, simd) + local;
    if (i < params.x) prefix[i] = result;
    if (simd == count - 1 && lane == width - 1) totals[group] = result;
}

kernel void addBases(device uint *prefix [[buffer(0)]],
                     device const uint *upper [[buffer(1)]],
                     constant uint &length [[buffer(2)]],
                     uint i [[thread_position_in_grid]],
                     uint group [[threadgroup_position_in_grid]]) {
    if (i < length && group != 0) prefix[i] += upper[group - 1];
}
