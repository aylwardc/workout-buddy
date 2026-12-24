// c++ -std=c++17 -O2 infer.cpp -o infer
// ./infer model.lnt features.f32 result.f32
// Raw little-endian float32, no header. Input is one normalized, unpadded
// [2 or 11, T] array. Output is [4, T] (density, then three phase logits).
// The density sum is also printed to standard output.
#include "lift_net.h"
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>

static std::vector<uint8_t> read_file(const char *path, size_t limit) {
  std::ifstream file(path, std::ios::binary | std::ios::ate);
  const std::streamoff size = file.tellg();
  if (size <= 0 || static_cast<uintmax_t>(size) > limit)
    throw std::runtime_error("Invalid file size or unreadable file");
  std::vector<uint8_t> bytes(size);
  if (!file.seekg(0).read(reinterpret_cast<char *>(bytes.data()), size))
    throw std::runtime_error("Incomplete input file");
  return bytes;
}

int main(int argc, char **argv) try {
  if (argc != 4) {
    std::cerr << "Usage: infer model.lnt features.f32 result.f32\n";
    return 2;
  }
  ln::Net net;
  const auto model = read_file(argv[1], 42 + 4 * ln::floatsFor(ln::FUSION));
  if (!ln::load(model.data(), model.size(), net))
    throw std::runtime_error("Invalid model");
  const int channels = net.kind == ln::FUSION ? 11 : 2;
  const auto bytes = read_file(argv[2], std::numeric_limits<int>::max());
  if (bytes.size() % (channels * 4))
    throw std::runtime_error("Expected whole float32 channels");
  const int T = bytes.size() / (channels * 4);
  std::vector<float> features(channels * T), result(4 * T);
  for (size_t i = 0; i < features.size(); ++i) {
    uint32_t bits = 0;
    for (unsigned j = 0; j < 4; ++j) bits |= uint32_t(bytes[4*i+j]) << (8*j);
    memcpy(&features[i], &bits, 4);
    if (!std::isfinite(features[i])) throw std::runtime_error("Non-finite input");
  }
  if (!ln::forward(net, features.data(), channels, T, result.data(), result.data() + T))
    throw std::runtime_error("Inference failed");
  std::ofstream out(argv[3], std::ios::binary);
  for (float value : result) {
    if (!std::isfinite(value)) throw std::runtime_error("Non-finite output");
    uint32_t bits;
    memcpy(&bits, &value, 4);
    for (unsigned j = 0; j < 4; ++j) out.put(static_cast<char>(bits >> (8*j)));
  }
  out.close();
  if (!out) throw std::runtime_error("Cannot write result");
  std::cout << std::setprecision(17) << ln::sum(result.data(), T) << '\n';
  return 0;
} catch (const std::exception &error) {
  std::cerr << error.what() << '\n';
  return 1;
}
