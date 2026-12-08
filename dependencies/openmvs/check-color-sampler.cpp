#include "libs/Common/Common.h"
#include <cmath>
#include <cstdio>

int main() {
    SEACAVE::Image8U3 image(8, 16);
    for (int y = 0; y < image.rows; ++y) {
        for (int x = 0; x < image.cols; ++x) {
            for (int channel = 0; channel < 3; ++channel) {
                image(y, x)[channel] = static_cast<uint8_t>(20 + 6 * y + 4 * x + 40 * channel);
            }
        }
    }
    using Linear = SEACAVE::Sampler::Linear<float>;
    const auto sampled = image.sample<Linear, SEACAVE::Pixel32F>(Linear{}, {1.25f, 2.5f});
    std::printf("Sample RGB channels = %.4f %.4f %.4f; expected = 40 80 120\n",
                sampled[0], sampled[1], sampled[2]);
    for (int channel = 0; channel < 3; ++channel) {
        if (!std::isfinite(sampled[channel]) || std::abs(sampled[channel] - (40 + 40 * channel)) > 1e-4f) {
            return 1;
        }
    }
    return 0;
}
