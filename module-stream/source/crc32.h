/* crc32.h -- zlib CRC-32 (PROTOCOL.md SS2.7): IEEE 802.3, reflected,
 * poly 0xEDB88320, init 0xFFFFFFFF, final XOR 0xFFFFFFFF.
 * Test vector: crc32("123456789") == 0xCBF43926. */
#ifndef WCF_CRC32_H
#define WCF_CRC32_H
#include <stddef.h>
#include <stdint.h>
uint32_t wcf_crc32(const uint8_t *data, size_t len);
#endif
