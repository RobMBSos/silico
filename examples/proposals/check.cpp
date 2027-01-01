// Check every ordered input pair against native unsigned multiplication.
// The fixed testbench separately covers stalls, reset, four-state RTL and gates.
#include "Vmul16.h"
#include <cstdint>
#include <cstdio>
#include <cstdlib>

// Multiplication by an odd number permutes the 32-bit words. Mix the two
// operands to exercise changes on both ports between successive clocks.
static uint32_t pair_at(uint64_t index) {
    return static_cast<uint32_t>(index) * 2654435761u;
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    const unsigned latency = std::strtoul(argv[1], nullptr, 10);
    if (latency > 8) return 2;
    const uint64_t pairs = uint64_t{1} << 32;
    Vmul16 dut;
    dut.rst = 1;
    dut.in_valid = 0;
    dut.a = dut.b = 0;
    for (int i = 0; i < 16; ++i) {
        dut.clk = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
    }
    dut.rst = 0;
    for (uint64_t cycle = 0; cycle < pairs + latency + 8; ++cycle) {
        const uint32_t input = pair_at(cycle);
        dut.in_valid = (cycle < pairs);
        dut.a = input >> 16;
        dut.b = input & 65535u;
        dut.clk = 0;
        dut.eval();
        // Check before the rising edge, just as in the task testbench.
        const bool valid = cycle >= latency && cycle < pairs + latency;
        const uint32_t word = pair_at(cycle - latency);
        const uint32_t a = word >> 16, b = word & 65535u;
        if (dut.out_valid != valid || (valid && dut.p != a * b)) {
            std::fprintf(stderr,
                "Mismatch at cycle %llu, valid %u expected %u, %u * %u returned %u, expected %u\n",
                static_cast<unsigned long long>(cycle), unsigned(dut.out_valid),
                unsigned(valid), a, b, uint32_t(dut.p), a * b);
            return 1;
        }
        dut.clk = 1;
        dut.eval();
    }
    dut.final();
    std::printf("PASS 4294967296 pairs, latency %u\n", latency);
    return 0;
}
