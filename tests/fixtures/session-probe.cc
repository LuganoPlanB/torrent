// Local direct-engine boundary experiment; never installed in the terminal artifact.
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <torrent/download/download.h>
#include <torrent/download_info.h>
#include <torrent/exceptions.h>
#include <torrent/object.h>
#include <torrent/object_stream.h>
#include <torrent/runtime/download_manager.h>
#include <torrent/runtime/runtime.h>
#include <torrent/torrent.h>

int main(int argc, char** argv) {
  if (argc != 2) return 2;
  torrent::initialize_main_thread();
  torrent::initialize();
  try {
    auto metadata = std::make_unique<torrent::Object>();
    std::ifstream input(argv[1], std::ios::binary);
    if (!(input >> *metadata)) throw std::runtime_error("invalid fixture");
    auto duplicate = std::make_unique<torrent::Object>(*metadata);
    auto* manager = torrent::runtime::download_manager();
    auto download = manager->add_new(std::move(metadata), 0);
    if (!download.is_valid() || manager->size() != 1) throw std::runtime_error("add failed");
    try {
      manager->add_new(std::move(duplicate), 0);
      throw std::runtime_error("duplicate accepted");
    } catch (const torrent::input_error&) {}
    std::cout << "PASS direct add snapshot_count=" << manager->size() << " duplicate rejected id=";
    for (unsigned char byte : download.info()->hash())
      std::cout << std::uppercase << std::hex << std::setw(2) << std::setfill('0') << unsigned(byte);
    std::cout << '\n';
    manager->remove(download);
    if (!manager->empty()) throw std::runtime_error("remove failed");
    torrent::cleanup();
    std::cout << "PASS direct remove cleanup\n";
    return 0;
  } catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    torrent::cleanup();
    return 1;
  }
}
