cmake_minimum_required(VERSION 3.14)
project(cpp-numerical-methods LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# Add common include directory
include_directories(${CMAKE_SOURCE_DIR}/include)

# Gather all source files
file(GLOB SOURCES "src/*.cpp")

# Create individual executables for each method
foreach(SOURCE_FILE ${SOURCES})
    get_filename_component(EXECUTABLE_NAME ${SOURCE_FILE} NAME_WE)
    add_executable(${EXECUTABLE_NAME} ${SOURCE_FILE})
endforeach()

# A convenience target that builds everything
add_custom_target(all_methods ALL DEPENDS ${SOURCES})

# Installation rules (optional)
install(TARGETS DESTINATION bin)
